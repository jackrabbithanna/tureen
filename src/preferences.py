"""The Preferences dialog: the settings something reads today, and nothing else.

Descriptor-built rows are placed by their descriptors' groups, and only where a descriptor says it is shown.
Values kept as a column of another table have their own row classes, listed in `COLUMN_ROWS`, with the same
apply-at-once behaviour, as the remembered answers to approvals have (`RulesList`) the person's instructions for every agent (`OwnInstructions`) and the texts an agent is given (`AgentWords`); so do the settings that name a
model (`ModelRow`: the default model and quick ask's, on the General page, then how to bind a key to quick ask,
`QuickAskKeyRow`, and the key the desktop's portal binds, `QuickAskShortcutRow`). Groups stand in the order of `ORDER`; the built-in roles' models are a list of pickers
(`RolesList`). Every row writes the value for every profile, but on the MCP clients page, whose rows are the `mcp` profile's own (`MCP_ROWS`, with the tools offered to
outside clients, the models they may use, the collections shared with them, the agents they may start (`McpAgents`) and the rules made for them), except HTTP's, which are global (`HTTP_KEYS`),
with how the listener is and its token (`McpHttp`). The MCP servers page lists the outside servers Tureen may use
(`McpServers`, step 6) and the time limits for every server (`SERVER_KEYS`). The Folders page (step 7) says where the
agent's commands run and why (`FolderMode`), with the settings of commands; lists the granted folders (`AgentFolders`),
the command prefixes allowed (`CommandRulesList`) and the files that hold secrets. The Memory page (step 17) has the switch
of the notes agents keep and the notes (`MemoryNotes`). A limit that names a model is a descriptor's row
(`ModelSettingRow`), told the models a tab may use (`_load_allowed`). The General page ends with the
settings file (`SettingsFileRows`, step 9): its export, its import and the imports that wait. A switch's row that
follows another (`FOLLOWS`: the desktop search's message text) cannot be changed while that one is off. Everything is read and
written through the engine's calls (`settings/...`, `hosts/update`, `rules/...`) on a worker, and a change made
anywhere comes back as its notice.
"""
import logging
import shlex
import time
from dataclasses import replace
from gettext import gettext as _
from typing import Optional

from gi.repository import Adw, GLib, Gtk, Pango

from . import flatpak
from .cli import names
from .drafts import Lane
from .engine import own
from .engine.errors import EngineError
from .rule_words import folder_lines
from .run_words import project_title
from .settings_descriptors import (ACTIVITY, APPROVALS, DESKTOP_SEARCH, FOLDER_COMMANDS, FOLDER_FILES, FOLDER_LIST,
                                   FOLDER_RULES, GENERAL, MEMORY_PAGE, MEMORY_SWITCH, NOTIFICATIONS, OWN_WORDS, RULES, TOOLS, Group, Page)
from .allowed_entries import merged
from .settings_policy import UNLIMITED, WRITE_ASKING
from .settings_registry import (DEFAULT_MODEL, LIMIT_KEYS, LIMIT_ROWS, MCP_CALL_SECONDS, MCP_HTTP as HTTP_ON, MCP_HTTP_PORT,
                                MCP_IDLE_SECONDS, MCP_START_SECONDS, QUICK_ASK_MODEL, QUICK_ASK_SHORTCUT, SEARCH_ENABLED,
                                SEARCH_MESSAGE_TEXT, default_registry)
from .widgets.agent_folders import AgentFolders, FolderMode, setting_question
from .widgets.mcp_agents import McpAgents
from .widgets.mcp_clients import McpCollections, McpHttp, McpModels, McpTools
from .widgets.mcp_servers import McpServers
from .widgets.memory_page import MemoryNotes
from .widgets.own_instructions import AgentWords, OwnInstructions
from .widgets.project_rules import AddNeverDialog, let_go, never_button, read_rules, replaced_words, rule_title
from .widgets.role_picker import RolePicker, entries_of
from .widgets.session_guards import RISK_ASKING, role_words
from .widgets.setting_rows import ModelSettingRow, SettingRow, UnstoppedNotes
from .widgets.timeline import plain, visible_line

log = logging.getLogger(__name__)

# How a bind of quick ask's key ended, as `global_shortcut` names it; spelt here so that opening Preferences loads
# nothing of that module before the application's client is asked for (held equal by `test_preferences`).
SHORTCUT_BOUND, SHORTCUT_CANCELLED, SHORTCUT_NO_ANSWER = 'bound', 'cancelled', 'no-answer'

HOSTS = Group('hosts', GENERAL, lambda: _('Hosts'))
# The models asked when nothing else says which (step 8, WP-209): commands' and quick ask's, and quick ask's own.
MODELS = Group('models', GENERAL, lambda: _('Models'))
ROLES = Group('roles', TOOLS, lambda: _('Roles'),
              lambda: _('The model each role uses, in every session that does not choose its own.'))
# The texts an agent is given that a person may change (step 22, WP-431), beside the person's own.
AGENT_WORDS = Group('agent_words', TOOLS, lambda: _('Instructions for Agents'),
                    lambda: _('Texts Tureen sends an agent, or the model that writes its summary, when they are needed. A session '
                              'may have its own.'))
# The notes agents keep between sessions, by the folder each is for (step 17, WP-375), under the switch `agent.memory`.
NOTES = Group('notes', MEMORY_PAGE, lambda: _('Notes'))
# The settings file (step 9, WP-229), last on the General page.
SETTINGS_FILE = Group('settings_file', GENERAL, lambda: _('Settings File'),
                      lambda: _('Carries your settings, rules, allowed models, roles, hosts, servers and folders to '
                                'another computer. Never a key or other secret.'))


class DefaultHostRow:
    """`hosts.is_default`, chosen among the configured hosts. New tabs start with it. The window tells the row of
    a change to the directory's hosts, its own among them."""

    def __init__(self, context):
        self.context = context
        self.hosts = []
        self.closed = False
        self.row = Adw.ComboRow(title=_('Default Host'), subtitle=_('New tabs start with this host.'))
        self._handler = self.row.connect('notify::selected', self._picked)
        self.refresh()

    def refresh(self):
        self.hosts = list(self.context.directory.hosts)
        names = [host['name'] for host in self.hosts] or [_('No hosts configured')]
        # With no host marked, new tabs start with the first, so that is the one shown.
        selected = next((i for i, host in enumerate(self.hosts) if host['default']), 0)
        self.row.handler_block(self._handler)
        try:
            self.row.set_model(Gtk.StringList.new(names))
            self.row.set_selected(selected)
        finally:
            self.row.handler_unblock(self._handler)
        self.row.set_sensitive(bool(self.hosts))

    def _picked(self, *args):
        index = self.row.get_selected()
        if index >= len(self.hosts) or self.hosts[index]['default']:
            return
        directory, host_id = self.context.directory, self.hosts[index]['id']

        def work():
            listing = None
            try:
                self.context.engine.update_host({'id': host_id, 'isDefault': True})
            except EngineError:
                pass  # removed meanwhile: the row shows the hosts as they are now
            except Exception:
                log.exception('The default host could not be set')
            try:
                listing = directory.fetch()
            except Exception:
                log.exception('The hosts could not be read')
            GLib.idle_add(self._written, listing)
        self.context.services.control.submit(work)

    def _written(self, listing):
        if listing is not None:
            self.context.directory.apply(listing)  # tells the window, which tells this row
        if not self.closed:
            self.refresh()
        return False

    def close(self):
        self.closed = True


class ModelRow:
    """A setting that names a model (`setting`), with a role's picker (`RolePicker`) offering the models a tab may use
    (`allowedModels/list`'s `applies`) and, first, `none` for no value of its own. Read as it is made, and again on a
    notice of the setting, of the allowed models or of the hosts; a choice is written at once
    (`settings/set`, `settings/clear`); a write refused is said under the row."""
    setting = ''

    def __init__(self, context) -> None:
        self.context = context
        self.engine, self.directory = context.engine, context.directory
        self.closed = False
        self.loaded = False
        descriptor = default_registry().get(self.setting)
        self.row = Adw.ActionRow(title=descriptor.label(), subtitle=descriptor.help())
        self.help = descriptor.help()
        self.picker = RolePicker(self.directory, 'chat', descriptor.label(), self.none(),
                                 explicit=self.setting == QUICK_ASK_MODEL)
        self.picker.connect('changed', lambda picker: self._write(picker.selection()))
        self.row.add_suffix(self.picker)
        self._disconnect = [self.directory.connect('settings', self._noticed),
                            self.directory.connect('roles', lambda *args: self.refresh()),
                            self.directory.connect('hosts', lambda *args: self.refresh())]
        self.refresh()

    def none(self) -> str:
        return _('None')

    def allowed(self, entries):
        return entries

    def binding(self, value):
        """The (host id, model) a stored value names, or None."""
        return (value['hostId'], value['model']) if isinstance(value, dict) else None

    def value(self, binding):
        return {'hostId': binding[0], 'model': binding[1]}

    def _noticed(self, keys):
        if self.setting in keys:
            self.refresh()

    def refresh(self):
        if self.closed:
            return
        engine, key = self.engine, self.setting

        def work():
            found = error = None
            try:
                found = (engine.get_settings({'keys': [key]})['values'][key]['value'],
                         engine.list_allowed_models({'profile': 'tab'})['applies'])
            except Exception as exc:
                log.exception('The model of %s could not be read', key)
                error = str(exc) or _('Error occurred.')
            GLib.idle_add(self._read, found, error)
        self.context.services.control.submit(work)

    def _read(self, found, error):
        if self.closed:
            return False
        if found is None:
            self._say(error)
            return False
        value, allowed = found
        self.loaded = True
        self.picker.set_allowed(self.allowed(entries_of(allowed)))
        self.picker.select(self.binding(value))
        return False

    def _say(self, words):
        self.row.set_subtitle(words or self.help)
        if words:
            self.row.add_css_class('error')
        else:
            self.row.remove_css_class('error')

    def _write(self, binding):
        engine, key = self.engine, self.setting

        def work():
            error = None
            try:
                if binding is None:
                    engine.clear_setting({'key': key})
                else:
                    engine.set_setting({'key': key, 'value': self.value(binding)})
            except EngineError as exc:
                error = str(exc)
            except Exception as exc:
                log.exception('%s could not be set', key)
                error = str(exc) or _('Error occurred.')
            GLib.idle_add(self._written, error)
        self._say('')
        self.context.services.control.submit(work)

    def _written(self, error):
        if not self.closed:
            self._say(error)
            if error:
                self.refresh()  # shows what is stored, the choice refused undone
        return False

    def close(self):
        self.closed = True
        for disconnect in self._disconnect:
            disconnect()
        self.picker.dispose_picker()


class DefaultModelRow(ModelRow):
    """`default_model`: a model of the default host (the first with none marked, as `DefaultHostRow` shows it), which
    commands and quick ask use; its picker offers that host alone."""
    setting = DEFAULT_MODEL.key

    def allowed(self, entries):
        host = self.directory.default()
        return merged(entries or [(None, None)], [(host['id'] if host else '', None)])

    def binding(self, value):
        host = self.directory.default()
        return (host['id'], value) if isinstance(value, str) and value and host is not None else None

    def value(self, binding):
        return binding[1]


class QuickAskModelRow(ModelRow):
    """`quick_ask.model`: the model quick ask asks, on any host; none, and it asks the default model."""
    setting = QUICK_ASK_MODEL

    def none(self) -> str:
        return _('Default model')


def quick_ask_command() -> str:
    """What a key bound to quick ask runs (`tureen quick-ask`, WP-210): in the Flatpak, the Flatpak's own start of it."""
    if flatpak.in_flatpak():
        return f'flatpak run {flatpak.app_id()} {names.QUICK_ASK}'
    return f'tureen {names.QUICK_ASK}'


class QuickAskKeyRow:
    """How to open quick ask with a key: a custom shortcut of the desktop's, made in GNOME Settings, and the command
    to give it, which can be selected and copied. Tureen binds no key itself."""

    def __init__(self, context) -> None:
        self.row = Adw.ActionRow(title=_('To open quick ask with a key, add a custom shortcut in GNOME Settings, under '
                                         'Keyboard → View and Customize Shortcuts → Custom Shortcuts, with this '
                                         'command:'),
                                 subtitle=quick_ask_command(), use_markup=False, subtitle_selectable=True)

    def refresh(self) -> None:
        pass

    def close(self) -> None:
        pass


class QuickAskShortcutRow:
    """`quick_ask.shortcut`: a key for quick ask that the desktop binds through its Global Shortcuts portal (step 8,
    WP-211), by the application's one client (`shortcut()` gives it; one session a process), and shown only once the
    portal is known to offer it. Off, Set Shortcut… asks the desktop, which shows its dialog: bound, the setting is
    written true and the key shown as the desktop words it; cancelled, nothing changes; refused or unanswered, said.
    On, the key is shown (bound again silently if the client is not bound yet) and Turn Off writes the setting false
    and closes the session. Only the button waits for the desktop."""
    setting = QUICK_ASK_SHORTCUT
    portal = True

    def __init__(self, context, shortcut=None) -> None:
        self.context, self.engine = context, context.engine
        self.closed = False
        self.on: Optional[bool] = None  # the setting, once read
        self.waiting = False
        self.failure: Optional[str] = None
        descriptor = default_registry().get(self.setting)
        self.help = descriptor.help()
        self.row = Adw.ActionRow(title=descriptor.label(), subtitle=self.help, visible=False, use_markup=False)
        self.button = Gtk.Button(label=_('Set Shortcut…'), valign=Gtk.Align.CENTER, sensitive=False)
        self.button.connect('clicked', lambda *args: self._clicked())
        self.row.add_suffix(self.button)
        self.client = shortcut() if shortcut is not None else None
        self._disconnect = [context.directory.connect('settings', self._noticed)]
        if self.client is not None:
            self.client.available(self._available)

    def _available(self, offered):
        if offered and not self.closed:
            self.row.set_visible(True)
            self.refresh()

    def _noticed(self, keys):
        if self.setting in keys:
            self.refresh()

    def refresh(self) -> None:
        if self.closed or not self.row.get_visible():
            return
        engine, key = self.engine, self.setting

        def work():
            try:
                found = engine.get_settings({'keys': [key]})['values'][key]['value'] is True
            except Exception as exc:
                log.exception('%s could not be read', key)
                found = str(exc) or _('Error occurred.')
            GLib.idle_add(self._read, found)
        self.context.services.control.submit(work)

    def _read(self, found):
        if self.closed:
            return False
        if isinstance(found, str):
            self.failure = found
        else:
            self.on = found
            if found and self.client.trigger is None and not self.waiting:
                self._bind()
        self._show()
        return False

    def _show(self):
        if self.waiting:
            subtitle = _('Waiting for the desktop…')
        elif self.failure:
            subtitle = self.failure
        elif self.on and self.client.trigger:
            subtitle = f'{self.client.trigger}\n{self.help}'
        else:
            subtitle = self.help
        self.row.set_subtitle(subtitle)
        if self.failure and not self.waiting:
            self.row.add_css_class('error')
        else:
            self.row.remove_css_class('error')
        self.button.set_label(_('Turn Off') if self.on else _('Set Shortcut…'))
        self.button.set_sensitive(self.on is not None and not self.waiting)

    def _clicked(self):
        if self.on is None or self.waiting:
            return
        self.failure = None
        if self.on:
            self.on = False
            self.client.unbind()
            self._write(False)
        else:
            self._bind()
        self._show()

    def _bind(self):
        self.waiting = True
        self.client.bind(self._bound)

    def _bound(self, state, words):
        """What the desktop answered: bound (the setting written true where it was not), cancelled (written false
        where it was on, as the application does), refused, failed or unanswered (said)."""
        if self.closed:
            return
        self.waiting = False
        if state == SHORTCUT_BOUND:
            if not self.on:
                self.on = True
                self._write(True)
        elif state == SHORTCUT_CANCELLED:
            if self.on:
                self.on = False
                self._write(False)
        elif state == SHORTCUT_NO_ANSWER:
            self.failure = _('The desktop did not answer.')
        else:
            self.failure = _('The desktop did not set the shortcut: {0}').format(words or _('Error occurred.'))
        self._show()

    def _write(self, value):
        engine, key = self.engine, self.setting

        def work():
            error = None
            try:
                engine.set_setting({'key': key, 'value': value})
            except Exception as exc:
                log.exception('%s could not be set', key)
                error = str(exc) or _('Error occurred.')
            GLib.idle_add(self._written, error)
        self.context.services.control.submit(work)

    def _written(self, error):
        if not self.closed and error:
            self.failure = error
            self._show()
        return False

    def close(self) -> None:
        self.closed = True
        for disconnect in self._disconnect:
            disconnect()


class SettingsFileRows:
    """The settings file (`SETTINGS_FILE`): Export… and Import… (`widgets.import_confirm`), each saying under it what
    it did, and, while imports wait for confirmation, how many, with Review…, which opens the oldest. Made with the
    window's imports (`settings_file`): what waits is read as the dialog opens and each time it is read again."""
    settings_file = True

    def __init__(self, context, imports) -> None:
        self.imports = imports
        self.closed = False
        self.export_row = Adw.ActionRow(title=_('Export Settings'), use_markup=False, subtitle_lines=0)
        self.export_button = Gtk.Button(label=_('Export…'), valign=Gtk.Align.CENTER)
        self.export_button.connect('clicked', lambda *_args: imports.export(self.export_row, self._exported))
        self.export_row.add_suffix(self.export_button)
        self.import_row = Adw.ActionRow(title=_('Import Settings'), use_markup=False, subtitle_lines=0)
        self.import_button = Gtk.Button(label=_('Import…'), valign=Gtk.Align.CENTER)
        self.import_button.connect('clicked', lambda *_args: imports.choose_import(self.import_row, self._imported))
        self.import_row.add_suffix(self.import_button)
        self.waiting_row = Adw.ActionRow(use_markup=False, visible=False)
        self.review_button = Gtk.Button(label=_('Review…'), valign=Gtk.Align.CENTER)
        self.review_button.connect('clicked', lambda *_args: imports.review(self.waiting_row))
        self.waiting_row.add_suffix(self.review_button)
        self.group_rows = [self.export_row, self.import_row, self.waiting_row]
        self._disconnect = imports.connect(self._waiting)
        self._waiting(imports.waiting)
        imports.read()

    def _said(self, row, words, failed) -> None:
        if self.closed:
            return
        row.set_subtitle(plain(words))
        if failed:
            row.add_css_class('error')
        else:
            row.remove_css_class('error')
        dialog = row.get_ancestor(Adw.PreferencesDialog)
        if dialog is not None and not failed:
            dialog.add_toast(Adw.Toast(title=plain(words.split('\n')[0]), use_markup=False))

    def _exported(self, words, failed) -> None:
        self._said(self.export_row, words, failed)

    def _imported(self, words, failed) -> None:
        self._said(self.import_row, words, failed)

    def _waiting(self, waiting) -> None:
        if self.closed:
            return
        from .widgets.import_confirm import imports_words
        self.waiting_row.set_title(imports_words(len(waiting)))
        self.waiting_row.set_visible(bool(waiting))

    def refresh(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True
        self._disconnect()


def _when(stamp) -> str:
    return time.strftime('%Y-%m-%d %H:%M', time.localtime(own.seconds(stamp)))


def rule_details(rule: dict) -> str:
    """Where a project's allowance for a command holds, then when a rule was made and last used, and where it came from when that
    was not a tab, one to a line."""
    lines = [*folder_lines(rule, visible_line), _('Added {date}').format(date=_when(rule['addedAt'])),
             _('Last used {date}').format(date=_when(rule['lastUsedAt'])) if rule['lastUsedAt']
             else _('Never used')]
    origin = {'cli': _('Added from the command line'), 'mcp': _('Added from an MCP client'),
              'agent': _('Added from an agent run')}.get(rule.get('addedProfile') or '')
    if origin:
        lines.append(origin)
    if rule['profile'] == 'mcp':
        lines.append(_('For MCP clients only'))
    return '\n'.join(lines)


class RulesList:
    """The remembered answers to approvals (`rules/list`, those of `profile` alone where it is set), a row for each
    with a button that removes it (`rules/delete`). The list is read as it is made, and again for each rules notice,
    when the hosts change (a host removed takes its rules with no rules notice) and after a removal: a row goes when
    the list says so. A removal that fails leaves its row, which says so. A rule names a tool by its title
    (`Directory.tools`), a host by its name, or as removed, and an outside MCP server by its name (`servers/list`,
    read with the rules where one names a server, and again when a server one names changes). Given `kind`, the rules
    of that kind alone.

    **The list is of the rules for everywhere.** Under it, where `in_projects`, each project that has rules of its own (step 23,
    WP-439), an archived one too, since its rules hold in its sessions, has a group under its name (`groups`, by the project's
    id, each with its `rows` by the rule's id), the projects in the order the directory has them: an allowance for a command says
    the folders it holds in, and one that holds nowhere says so. **Add Never…** in its heading is `rules/addNever`'s dialog. The
    groups follow the notices of the rules and of the projects, a folder taken out of one among these; a group stays the same
    widget while its project has rules. A rule whose project the window does not know yet, or no more, is shown nowhere: never
    among those for everywhere."""
    profile: Optional[str] = None
    kind: Optional[str] = None
    in_projects = True

    def __init__(self, context) -> None:
        self.context = context
        self.engine, self.directory = context.engine, context.directory
        self.rules = None  # as the last `rules/list` gave them; None until read
        self.of_projects: list = []  # the rules of projects, as read with them
        self.rows: dict = {}  # id -> Adw.ActionRow, of those for everywhere
        self.buttons: dict = {}  # id -> its row's remove button, a project's rules' too
        self.removing: set = set()
        self.failures: dict = {}  # id -> why its removal failed
        self.closed = False
        self._reading = self._again = False
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.list.add_css_class('boxed-list')
        self.placeholder = Gtk.Label(wrap=True, margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        self.placeholder.add_css_class('dim-label')
        self.list.set_placeholder(self.placeholder)
        self.groups: dict = {}  # a project's id -> its parts: `box`, `heading`, `add`, `list` and `rows`
        self.dialog: Optional[AddNeverDialog] = None  # the last one opened here
        self._wanted: Optional[str] = None  # the project whose group is to come into view (`show_project`)
        self.projects = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, visible=False)
        self.row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.row.append(self.list)
        self.row.append(self.projects)
        self.servers: dict = {}  # an outside MCP server's id -> its name, for its tools' rules
        self._disconnect = [self.directory.connect('rules', lambda ids: self.refresh()),
                            self.directory.connect('tools', lambda: self._show()),
                            self.directory.connect('servers', self._servers_moved)]
        if self.in_projects:
            # A folder taken out of a project changes where its rules hold, with no notice of the rules.
            self._disconnect.append(self.directory.connect('projects', self.refresh))
        if self.directory.tools is None:
            self.directory.reload_tools()
        self.refresh()

    @property
    def loaded(self):
        return self.rules is not None

    def refresh(self):
        """Read the rules again on a worker. One read at a time; asked during one, another follows it."""
        if self.closed:
            return
        if self._reading:
            self._again = True
            return
        self._reading, self._again = True, False
        engine = self.engine
        params = {**({'profile': self.profile} if self.profile is not None else {}),
                  **({'kind': self.kind} if self.kind else {})}

        asked = [params, *([{**params, 'ofProjects': True}] if self.in_projects else [])]

        def work():
            listing = error = None
            try:
                listing = read_rules(engine, *asked)
            except Exception as exc:
                log.exception('The rules could not be read')
                error = str(exc) or _('Error occurred.')
            GLib.idle_add(self._read, listing, error)
        self.context.services.control.submit(work)

    def _servers_moved(self, ids):
        """A server changed: its rules' words read again only where a rule shown is of one of them, a server's
        start, failure or ending among the changes told."""
        if any(rule['kind'] == 'mcp_tool' and rule.get('serverId') in (ids or ())
               for rule in (*(self.rules or ()), *self.of_projects)):
            self.refresh()

    def _read(self, listing, error):
        self._reading = False
        if self.closed:
            return False
        if self._again:
            self.refresh()
        if listing is not None:
            self.rules, *projects, self.servers = listing
            self.of_projects = projects[0] if projects else []
            ids = {rule['id'] for rule in (*self.rules, *self.of_projects)}
            self.failures = {key: value for key, value in self.failures.items() if key in ids}
            self._show()
            if not self._reading:
                self._reveal()
        else:
            if not self.rows:
                self.placeholder.set_label(error)
            if not self._reading:
                self._wanted = None  # a later read, for another reason, brings nothing into view
        return False

    def empty(self) -> str:
        return _('No remembered rules for everywhere') if self.of_projects else _('No remembered rules')

    def _show(self):
        if self.closed or self.rules is None:
            return
        self.buttons = {}
        self.placeholder.set_label(self.empty())
        self.rows = self._fill(self.list, self.rows, self.rules)
        self._show_projects()

    def _fill(self, listed, rows, rules) -> dict:
        """Have `listed`, whose rows are `rows`, show these rules; its rows now, by the rule's id."""
        let_go(listed)
        for row in rows.values():
            listed.remove(row)
        rows = {rule['id']: self._make(rule) for rule in rules}
        for row in rows.values():
            listed.append(row)
        return rows

    def _show_projects(self):
        """The groups, in the projects' order; one of a project with no rule left goes, its rows and buttons with it."""
        held: dict = {}
        for rule in self.of_projects:
            held.setdefault(rule['projectId'], []).append(rule)
        shown = [project for project in self.directory.projects if project['id'] in held]
        for gone in set(self.groups) - {project['id'] for project in shown}:
            box = self.groups.pop(gone)['box']
            let_go(box)
            self.projects.remove(box)
        before = None
        for project in shown:
            group = self.groups.get(project['id']) or self._group(project['id'])
            # As the notes' groups are headed: a project named Everywhere does not read as the rules for everywhere.
            title = project_title(project['name'], project['archivedAt'] is not None)
            if group['heading'].get_text() != title:
                group['heading'].set_text(title)
                group['add'].update_property([Gtk.AccessibleProperty.DESCRIPTION], [title])
                group['list'].update_property([Gtk.AccessibleProperty.LABEL], [title])
            group['add'].set_visible(project['archivedAt'] is None)  # an archived one takes no new rule from the person
            group['rows'] = self._fill(group['list'], group['rows'], held[project['id']])
            if group['box'].get_prev_sibling() is not before:
                self.projects.reorder_child_after(group['box'], before)
            before = group['box']
        self.projects.set_visible(bool(shown))

    def _group(self, project_id) -> dict:
        heading = Gtk.Label(xalign=0, hexpand=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=['heading'],
                            accessible_role=Gtk.AccessibleRole.HEADING)
        add = never_button()
        add.connect('clicked', lambda *_args: self.add_never(project_id))
        head = Gtk.Box(spacing=12)
        head.append(heading)
        head.append(add)
        about = Gtk.Label(xalign=0, wrap=True, css_classes=['dim-label', 'caption'])
        about.set_text(_('These hold in this project alone, beside those for everywhere. A Never wins over an Always, whichever of '
                         'the two is the project’s.'))
        listed = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'])
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for part in (head, about, listed):
            box.append(part)
        self.projects.append(box)
        self.groups[project_id] = {'box': box, 'heading': heading, 'add': add, 'list': listed, 'rows': {}}
        return self.groups[project_id]

    def add_never(self, project_id):
        """Add Never…, for a project that has rules; the rule it writes comes with its notice."""
        project = self.directory.project(project_id)
        if project is None or self.closed:
            return

        def added(result):
            preferences = self.row.get_ancestor(Adw.PreferencesDialog)
            if result['replaced'] and preferences is not None and not self.closed:
                preferences.add_toast(Adw.Toast(title=replaced_words(project['name']), use_markup=False))
        self.dialog = AddNeverDialog(self.context, project, added)
        self.dialog.present(self.row)

    def show_project(self, project_id):
        """Bring a project's group into view, once the rules are read anew; nothing where it has none by then."""
        self._wanted = project_id
        self.refresh()

    def _reveal(self):
        group = self.groups.get(self._wanted)
        self._wanted = None
        if group is None:
            return

        def laid(box, _clock):
            if box.get_height() <= 0:
                return GLib.SOURCE_CONTINUE  # shown just now, or the dialog with it: it has no place yet
            view = box.get_ancestor(Gtk.Viewport)
            if view is not None:
                view.scroll_to(box, None)
            if group['add'].get_visible():
                group['add'].grab_focus()
            return GLib.SOURCE_REMOVE
        group['box'].add_tick_callback(laid)

    def _make(self, rule):
        words = rule_title(self.directory, rule, self.servers)
        failure = self.failures.get(rule['id'])
        row = Adw.ActionRow(title=words, use_markup=False,
                            subtitle=failure or rule_details(rule))
        remove = Gtk.Button(icon_name='user-trash-symbolic', tooltip_text=_('Remove Rule'), valign=Gtk.Align.CENTER,
                            sensitive=rule['id'] not in self.removing)
        remove.add_css_class('flat')
        remove.update_property([Gtk.AccessibleProperty.LABEL], [_('Remove the rule: {rule}').format(rule=words)])
        remove.connect('clicked', lambda *args: self.remove(rule['id']))
        if failure:
            row.add_css_class('error')
            warning = Gtk.Image(icon_name='dialog-warning-symbolic', valign=Gtk.Align.CENTER, tooltip_text=failure)
            warning.add_css_class('error')
            row.add_suffix(warning)
        row.add_suffix(remove)
        self.buttons[rule['id']] = remove
        return row

    def remove(self, rule_id):
        """Remove a rule on a worker; the list is read again once it is done."""
        if rule_id in self.removing:
            return
        self.removing.add(rule_id)
        self.failures.pop(rule_id, None)
        self._show()
        engine = self.engine

        def work():
            error = None
            try:
                engine.delete_rule({'id': rule_id})
            except EngineError as exc:
                error = str(exc)
            except Exception as exc:  # the connection lost, or anything else: shown, never silent
                log.exception('The rule could not be removed')
                error = str(exc) or _('Error occurred.')
            GLib.idle_add(self._removed, rule_id, error)
        self.context.services.control.submit(work)

    def _removed(self, rule_id, error):
        self.removing.discard(rule_id)
        if self.closed:
            return False
        if error is not None:
            self.failures[rule_id] = _('The rule could not be removed: {error}').format(error=error)
            self._show()
        else:
            self.refresh()
        return False

    def close(self):
        self.closed = True
        for disconnect in self._disconnect:
            disconnect()
        if self.dialog is not None:
            self.dialog.force_close()


class RolesList:
    """The built-in roles' models for every session (`roles/list`'s `binding`): a picker for each, limited to the
    models a tab may use (`allowedModels/list`), first offering "None"; a choice binds the role (`roles/set`), "None"
    unbinds it (`roles/clear`). Read as it is made, and again on a notice of the roles or the allowed models, or when
    the hosts change; a write refused is said under the list."""

    def __init__(self, context) -> None:
        self.context = context
        self.engine, self.directory = context.engine, context.directory
        self.roles = None  # the built-in roles as `roles/list` gave them; None until read
        self.pickers: dict = {}  # name -> RolePicker
        self.closed = False
        self._reading = self._again = False
        self.row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'])
        self.list.update_property([Gtk.AccessibleProperty.LABEL], [_('Roles')])
        self.notice = Gtk.Label(wrap=True, xalign=0, visible=False, css_classes=['error'])
        self.row.append(self.list)
        self.row.append(self.notice)
        self._disconnect = [self.directory.connect('roles', lambda *args: self.refresh())]
        self.refresh()

    @property
    def loaded(self):
        return self.roles is not None

    def refresh(self):
        """Read the roles and the allowed models again on a worker. One read at a time; asked during one, another
        follows it."""
        if self.closed:
            return
        if self._reading:
            self._again = True
            return
        self._reading, self._again = True, False
        engine = self.engine

        def work():
            found = error = None
            try:
                found = (engine.list_roles()['roles'], engine.list_allowed_models()['allowed'])
            except Exception as exc:
                log.exception('The roles could not be read')
                error = str(exc) or _('Error occurred.')
            GLib.idle_add(self._read, found, error)
        self.context.services.control.submit(work)

    def _read(self, found, error):
        self._reading = False
        if self.closed:
            return False
        if self._again:
            self.refresh()
        if found is None:
            self._say(error)
            return False
        roles, allowed = found
        self.roles = [role for role in roles if role['builtin']]
        if list(self.pickers) != [role['name'] for role in self.roles]:
            self.list.remove_all()
            for picker in self.pickers.values():
                picker.dispose_picker()
            self.pickers = {}
            for role in self.roles:
                picker = RolePicker(self.directory, role['kind'], role['name'], _('None'))
                picker.connect('changed', lambda made, name=role['name']: self._bound(name, made.selection()))
                row = Adw.ActionRow(title=plain(role['name']), subtitle=role_words(role), use_markup=False)
                row.add_suffix(picker)
                self.pickers[role['name']] = picker
                self.list.append(row)
        for role in self.roles:
            picker = self.pickers[role['name']]
            picker.set_allowed(entries_of(allowed))
            binding = role.get('binding')
            picker.select((binding['hostId'], binding['model']) if binding else None)
        return False

    def _say(self, words):
        self.notice.set_text(plain(words))
        self.notice.set_visible(bool(words))

    def _bound(self, name, binding):
        engine = self.engine

        def work():
            error = None
            try:
                if binding is None:
                    engine.clear_role({'name': name})
                else:
                    engine.set_role({'name': name, 'hostId': binding[0], 'model': binding[1]})
            except EngineError as exc:
                error = str(exc)
            except Exception as exc:
                log.exception('The role could not be set')
                error = str(exc) or _('Error occurred.')
            GLib.idle_add(self._written, error)
        self._say('')
        self.context.services.control.submit(work)

    def _written(self, error):
        if not self.closed:
            self._say(error)
            self.refresh()  # shows what is stored, the choice refused undone
        return False

    def close(self):
        self.closed = True
        for disconnect in self._disconnect:
            disconnect()
        for picker in self.pickers.values():
            picker.dispose_picker()


class McpRulesList(RulesList):
    """The rules made for outside MCP clients alone (`rules/list` of profile `mcp`), as the Tools page lists them all."""
    profile = 'mcp'
    in_projects = False  # no rule of a project reaches an outside client's call

    def empty(self) -> str:
        return _('No rules for MCP clients')


class CommandRulesList(RulesList):
    """The command prefixes allowed or never allowed (`rules/list` of kind `command`) for the window's profile, ''
    (the user's own work: a tab's, and an agent's runs, judged as profile `agent`), on the Folders page; the Tools
    page lists them too, among every rule. A rule is kept for the profile, not for a folder: it covers a command in any
    folder, but for what a project allows, which says its folders. Each prefix is shown as a shell reads it, in a monospace
    font, as one line, marked Allow or Never."""
    kind = 'command'
    profile = ''

    def empty(self) -> str:
        return (_('No command rule for everywhere: each command asks as the mode above says, but where a project below has a rule')
                if self.of_projects else _('No command rule: each command asks as the mode above says'))

    def _make(self, rule):
        row = super()._make(rule)
        row.set_title(visible_line(shlex.join(rule['prefix'])))
        row.add_css_class('monospace')
        effect = _('Allow: runs without asking') if rule['effect'] == 'allow' else _('Never: refused without asking')
        if 'folders' in rule:  # a project's allowance, whose folders are in the details, or that it holds nowhere
            effect = _('Allow in this project: runs without asking in the folders below') if rule['holdsIn'] else ''
        if rule['id'] not in self.failures:
            row.set_subtitle('\n'.join([*([effect] if effect else []), rule_details(rule)]))
        return row


# The MCP clients page (step 5, WP-135): what programs that reach Tureen over MCP are offered and may do. Every
# client gets the same. HTTP's rows (WP-140) are for every profile: whether it is on, its port, then `McpHttp`.
MCP = Page('mcp', lambda: _('MCP Clients'), 'network-server-symbolic')
MCP_TOOLS = Group('mcp_tools', MCP, lambda: _('Tools'),
                  lambda: _('The tools programs that reach Tureen over MCP may list and call. A client may keep the '
                            'list it was given for up to a minute.'))
MCP_MODELS = Group('mcp_models', MCP, lambda: _('Models'),
                   lambda: _('The models an outside client’s calls may use, whatever the client asks for.'))
MCP_COLLECTIONS = Group('mcp_collections', MCP, lambda: _('Collections'),
                        lambda: _('An MCP client can search a collection you share here and read its documents whole. It '
                                  'may send what it reads to the company whose model it uses. None is shared to begin '
                                  'with.'))
MCP_AGENTS = Group('mcp_agents', MCP, lambda: _('Agents'),
                   lambda: _('An MCP client can start an agent you allow here, with a task in its own words. The agent '
                             'works in the folders you choose for it, with its own tools and models, and asks in Tureen '
                             'as it does for you. None is allowed to begin with.'))
MCP_APPROVALS = Group('mcp_approvals', MCP, lambda: _('When to Ask'),
                      lambda: _('For the calls of outside clients alone.'))
MCP_LIMITS = Group('mcp_limits', MCP, lambda: _('Limits'),
                   lambda: _('Counted for each outside client across its calls, which run one at a time.'))
MCP_RULES = Group('mcp_rules', MCP, lambda: _('Rules'),
                  lambda: _('Answers kept for outside clients alone. Remove one to be asked again.'))
MCP_HTTP = Group('mcp_http', MCP, lambda: _('HTTP'),
                 lambda: _('Programs on this computer may also reach Tureen over HTTP while Tureen is in use, each '
                           'request with the token. A client that starts “tureen mcp” needs none of this.'))
HTTP_KEYS = (HTTP_ON, MCP_HTTP_PORT)
# The profile whose own values the MCP clients page shows and writes, and those values: each key, its group and the
# help it is shown with there (None for its descriptor's own). The search a model's host runs has no row there: Network
# access decides it for outside clients.
MCP_PROFILE = 'mcp'
MCP_ROWS = (*((key, MCP_APPROVALS, (lambda: _('When to ask before a tool writes files.')) if key == WRITE_ASKING else None)
               for key in RISK_ASKING),
            ('limits.max_tool_calls', MCP_LIMITS,
             lambda: _('How many tools one outside client may call before its calls are refused. Empty means no '
                       'limit.')),
            ('limits.cost_budget', MCP_LIMITS,
             lambda: _('The most one outside client may spend on paid hosts. Empty means no budget.')))

# The MCP servers page (step 6, WP-156): the outside MCP servers Tureen may use, and the time limits for every server
# that has none of its own (`SERVER_KEYS`, for every profile).
SERVERS = Page('servers', lambda: _('MCP Servers'), 'network-workgroup-symbolic')
SERVERS_LIST = Group('mcp_servers', SERVERS, lambda: _('Servers'),
                     lambda: _('Outside MCP servers whose tools Tureen’s runs may use. Their tools and what they '
                               'return come from outside Tureen.'))
SERVERS_LIMITS = Group('mcp_servers_limits', SERVERS, lambda: _('Time Limits'),
                       lambda: _('For every server that has no time of its own.'))
SERVER_KEYS = (MCP_START_SECONDS, MCP_CALL_SECONDS, MCP_IDLE_SECONDS)

# The rows for values that are columns of other tables, by the group they are shown in. A row that reads a setting
# (`setting`) is placed only where the registry declares it.
COLUMN_ROWS = ((HOSTS, DefaultHostRow), (MODELS, DefaultModelRow), (MODELS, QuickAskModelRow), (MODELS, QuickAskKeyRow),
               (MODELS, QuickAskShortcutRow),
               (ROLES, RolesList), (OWN_WORDS, OwnInstructions), (AGENT_WORDS, AgentWords), (RULES, RulesList), (NOTES, MemoryNotes), (MCP_TOOLS, McpTools), (MCP_MODELS, McpModels),
               (MCP_COLLECTIONS, McpCollections), (MCP_AGENTS, McpAgents), (MCP_RULES, McpRulesList),
               (MCP_HTTP, McpHttp), (SERVERS_LIST, McpServers), (FOLDER_COMMANDS, FolderMode), (FOLDER_LIST, AgentFolders), (FOLDER_RULES, CommandRulesList),
               (SETTINGS_FILE, SettingsFileRows))
# The groups in the order they stand; any other after them, in the order met.
ORDER = (HOSTS.id, MODELS.id, NOTIFICATIONS.id, DESKTOP_SEARCH.id, ACTIVITY.id, SETTINGS_FILE.id, ROLES.id, OWN_WORDS.id,
         AGENT_WORDS.id, APPROVALS.id, *(group.id for group, _keys in LIMIT_ROWS), RULES.id, MEMORY_SWITCH.id, NOTES.id, MCP_TOOLS.id, MCP_MODELS.id, MCP_COLLECTIONS.id, MCP_AGENTS.id, MCP_APPROVALS.id, MCP_LIMITS.id, MCP_RULES.id, MCP_HTTP.id,
         SERVERS_LIST.id, SERVERS_LIMITS.id, FOLDER_COMMANDS.id, FOLDER_LIST.id, FOLDER_RULES.id, FOLDER_FILES.id)
# A switch's row that cannot be changed while another's switch is off, by key: the key it follows. Its value is kept.
FOLLOWS = {SEARCH_MESSAGE_TEXT: SEARCH_ENABLED}


class PreferencesDialog(Adw.PreferencesDialog):
    """The settings the window's engine keeps, by the descriptors of `registry` (the application's without).
    `shortcut` gives the application's client of the desktop's portal for quick ask's key, or None. `imports` is
    the window's imports of the settings file (`widgets.import_confirm.SettingsImports`); without, the dialog has its
    own, closed with it, which offers nothing but by its row."""
    __gtype_name__ = 'TureenPreferencesDialog'

    def __init__(self, context, registry=None, shortcut=None, imports=None, **kwargs):
        super().__init__(title=_('Preferences'), **kwargs)
        self.context = context
        self.engine = context.engine
        self._own_imports = imports is None
        if imports is None:
            from .widgets.import_confirm import SettingsImports
            imports = SettingsImports(context)
        self.imports = imports
        # The settings' reads and writes, one after another in the order asked, as the store's writer kept them.
        self.lane = Lane('TureenSettings')
        self._pages = {}
        self._groups = {}
        self.column_rows = []
        self.setting_rows = {}
        self.profile_rows = {}  # the `mcp` profile's own values, by key
        # The warnings under the limits that may be unlimited, for every profile's rows and for the `mcp` profile's.
        self.unstopped = UnstoppedNotes()
        self.profile_unstopped = UnstoppedNotes(MCP_PROFILE)
        registry = registry or default_registry()
        # HTTP's settings first: the group's other rows follow them.
        placed = [(MCP_HTTP, registry.get(key)) for key in HTTP_KEYS if key in registry]
        placed += [(SERVERS_LIMITS, registry.get(key)) for key in SERVER_KEYS if key in registry]
        placed += [(group, kind) for group, kind in COLUMN_ROWS
                   if getattr(kind, 'setting', None) is None or kind.setting in registry]
        placed += [(descriptor.group, descriptor) for descriptor in registry if descriptor.shown]
        placed += [(group, (registry.get(key), words)) for key, group, words in MCP_ROWS if key in registry]
        placed.sort(key=lambda item: (ORDER.index(item[0].id) if item[0].id in ORDER else len(ORDER),
                                      # The limits in their own order; any other rows in the order declared.
                                      LIMIT_KEYS.index(item[1].key) if getattr(item[1], 'key', None) in LIMIT_KEYS
                                      else 0))
        for group, what in placed:
            if isinstance(what, type):
                row = (what(context, shortcut) if getattr(what, 'portal', False)
                       else what(context, self.imports) if getattr(what, 'settings_file', False) else what(context))
                self.column_rows.append(row)
                if hasattr(row, 'group_rows'):  # rows of their own in the group, not one widget
                    for widget in row.group_rows:
                        self._group(group).add(widget)
                    continue
            elif isinstance(what, tuple):
                descriptor, words = what
                row = SettingRow(self.engine, self.lane.submit, replace(descriptor, help=words) if words else descriptor,
                                 profile=MCP_PROFILE)
                self.profile_rows[descriptor.key] = row
            else:
                row = (ModelSettingRow(context.directory, self.engine, self.lane.submit, what) if what.kind == 'model' else
                       SettingRow(self.engine, self.lane.submit, what, question=setting_question))
                self.setting_rows[what.key] = row
            self._group(group).add(row.row)
            if isinstance(row, SettingRow) and row.key in UNLIMITED:
                notes = self.profile_unstopped if row.profile else self.unstopped
                self._group(group).add(notes.note(row.key))
        for key, leader in FOLLOWS.items():
            if key in self.setting_rows and leader in self.setting_rows:
                self._follow(self.setting_rows[key], self.setting_rows[leader].row)
        self.closed = False
        self._unsubscribe = context.directory.connect('settings', self._changed)
        self._unfollow = context.directory.connect('roles', lambda *args: self._load_allowed())
        self.connect('closed', self._closed)
        self._load(list(self.setting_rows))
        self._load(list(self.profile_rows), MCP_PROFILE)
        self._load_allowed()

    @staticmethod
    def _follow(row, switch):
        """`row` available while `switch` is on: as it is turned, and as a stored value is shown on it."""
        def follow(*args):
            row.set_available(switch.get_active())
        switch.connect('notify::active', follow)
        follow()

    def _group(self, group):
        if group.id not in self._groups:
            if group.page.id not in self._pages:
                page = Adw.PreferencesPage(name=group.page.id, title=group.page.title(), icon_name=group.page.icon,
                                           description=group.page.description())
                self.add(page)
                self._pages[group.page.id] = page
            widget = Adw.PreferencesGroup(title=group.title(), description=group.description() or None)
            self._pages[group.page.id].add(widget)
            self._groups[group.id] = widget
        return self._groups[group.id]

    @property
    def loaded(self):
        """Whether every row has its value."""
        return all(row.loaded for row in [*self.setting_rows.values(), *self.profile_rows.values()])

    def _changed(self, keys):
        self._load([key for key in keys if key in self.setting_rows])
        self._load([key for key in keys if key in self.profile_rows], MCP_PROFILE)

    def _rows(self, profile):
        return self.profile_rows if profile else self.setting_rows

    def _load(self, keys, profile=None):
        """Read the values of `keys` on a worker, for every profile or `profile`'s own, and show them. The engine refuses
        the whole read for one key it does not know (a daemon of another build): that row says so, and the rest are read
        again without it."""
        if not keys:
            return

        def work():
            left = list(keys)
            while left:  # each round shows what is left, or takes a key away
                try:
                    values = self.engine.get_settings({'keys': left, **({'profile': profile} if profile else {})})['values']
                except Exception as exc:
                    data = getattr(exc, 'data', None)
                    unknown = data.get('key') if isinstance(data, dict) else None
                    if unknown in left:
                        log.warning('The setting %s is not known to the engine', unknown)
                        left = [key for key in left if key != unknown]
                        GLib.idle_add(self._failed, [unknown], _('The background service that is running does not know '
                                                                 'this setting.'), profile)
                        continue
                    log.exception('The settings could not be read')
                    GLib.idle_add(self._failed, left, str(exc) or _('Error occurred.'), profile)
                    return
                GLib.idle_add(self._refresh, values, profile)
                return
        self.lane.submit(work)  # after the writes asked before it, so it never shows an older value

    def _load_allowed(self):
        """The models a tab may use, read for the rows that name one: they offer no other. Not had, they offer every one."""
        rows = [row for row in self.setting_rows.values() if isinstance(row, ModelSettingRow)]

        def work():
            try:
                allowed = entries_of(self.engine.list_allowed_models({'profile': 'tab'})['applies'])
            except Exception:
                log.exception('The allowed models could not be read')
                return
            GLib.idle_add(show, allowed)

        def show(allowed):
            if not self.closed:
                for row in rows:
                    row.set_allowed(allowed)
            return False
        if rows and not self.closed:
            self.lane.submit(work)

    def _failed(self, keys, message, profile=None):
        if not self.closed:
            for key in keys:
                self._rows(profile)[key].failed(message)
        return False

    def _refresh(self, values, profile=None):
        if not self.closed:
            for key, found in values.items():
                self._rows(profile)[key].refresh(found['value'], found['layer'])
            notes = self.profile_unstopped if profile else self.unstopped
            notes.told(values)
        return False

    def hosts_changed(self):
        """A host was added, edited or removed, or the default host changed, here or elsewhere."""
        if not self.closed:
            for row in self.column_rows:
                row.refresh()

    def show_own_instructions(self):
        """Show the Tools page at Your Instructions."""
        self.set_visible_page_name(OWN_WORDS.page.id)
        for row in self.column_rows:
            if isinstance(row, OwnInstructions):
                row.show_field()

    def show_folder(self, folder_id):
        """Show the Folders page and, once the granted folders are read, the page of the one with this id over it."""
        self.set_visible_page_name(FOLDER_LIST.page.id)
        for row in self.column_rows:
            if isinstance(row, AgentFolders):
                row.show_folder(folder_id)

    def show_server(self, server_id, tools=False):
        """Show the MCP Servers page and, once the servers are read, the page of the one with this id over it; with `tools`,
        its tools in view."""
        self.set_visible_page_name(SERVERS.id)
        for row in self.column_rows:
            if isinstance(row, McpServers):
                row.show_server(server_id, tools)

    def show_project_rules(self, project_id):
        """Show the Tools page at a project's approval rules, every kind of them."""
        self.set_visible_page_name(RULES.page.id)
        for row in self.column_rows:
            if type(row) is RulesList:
                row.show_project(project_id)

    def _closed(self, *args):
        if self.closed:
            return
        self.closed = True
        self._unsubscribe()
        self._unfollow()
        for row in [*self.setting_rows.values(), *self.profile_rows.values(), *self.column_rows]:
            row.close()
        if self._own_imports:
            self.imports.close()
