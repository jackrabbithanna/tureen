"""The Agents group of Preferences' MCP clients page (step 16, WP-360): which saved agents outside MCP clients may start,
and in which folders (the setting `mcp_server.agents`). It reads and writes through the engine's calls on a lane of its
own (`mcp_clients.PageRead`): how each entry stands and what each saved agent has now from `agents/forClients`, the
granted folders from `folders/list`; and reads again on the notice of a change of the setting, the limit of tool calls,
the agents, the folders, the recipes, the tools, the hosts or the models MCP clients may use.

- **A row for each entry** says in one sentence what a client could have the agent do and where (`does_words`), its tools
  for files and commands named; or, marked as a warning, why clients cannot start it now (`state_words`): it has more
  than it was allowed with, which Allow Again allows; it is gone; a folder is no longer granted; its tool calls have no
  limit; or its model is not one clients may use, so that its runs are refused.
- **`AllowDialog`** chooses an agent (or edits one entry's folders), its working folder and the further ones among those
  granted, and shows the sentence as it would read. What is written as allowed is what the agent had as the dialog, or the
  row, last read it: what the person saw. A change since then leaves the entry widened, not allowed unseen.
- **Every write** reads the setting just before it and changes its own entry of it alone, so one made from a list read
  before another's change drops nothing. An edit of an entry removed meanwhile puts nothing back. Between that read and
  the write another window's write can still fall, and is then lost: the settings have no write that says what it was
  made from."""
from gettext import gettext as _, ngettext
from typing import Callable, Optional

from gi.repository import Adw, Gtk, Pango

from ..agent.allowance import EVERY, GONE, MOST_MINUTES, NO_LIMIT, NO_MODEL, NOT_GRANTED, PROFILE, WIDENED, model_entry
from ..settings_policy import MAX_TOOL_CALLS
from ..settings_registry import MCP_AGENTS
from .agent_folders import holder, trust_title
from .mcp_clients import PageRead
from .timeline import plain, visible_line
from .tool_switches import boxed

# The most names of what is new that a widened agent's row says.
MOST_NEW = 6


def _joined(pieces: list) -> str:
    """Words in a list: "a", "a and b", "a, b and c"."""
    if len(pieces) < 2:
        return ''.join(pieces)
    # Translators: the last two of a list of words, the first being all the others with commas between.
    return _('{first} and {last}').format(first=', '.join(pieces[:-1]), last=pieces[-1])


def does_words(agent: dict, folder: str, others: int, trust: Optional[str]) -> str:
    """What a client could have `agent` (of `agents/forClients`) do in `folder`, whose trust level is `trust`, and in
    `others` more folders, in one sentence, its tools for files and commands named."""
    said = {'read': _('read files ({tools})'), 'change': _('change files ({tools})'), 'run': _('run commands ({tools})'),
            'git': _('use git ({tools})')}
    pieces = [words.format(tools=', '.join(plain(name) for name in agent['reaches'][kind]))
              for kind, words in said.items() if agent['reaches'][kind]]
    if not pieces:
        if agent['outside']:
            return _('A client can have it work with its other tools, those of outside MCP servers among them. It has no '
                     'tool of Tureen’s for files or commands.')
        return _('A client can have it work with its other tools. It reaches no files and runs no commands.')
    if others:
        words = ngettext('A client can have it {what} in {folder}, and in {count} more folder.',
                         'A client can have it {what} in {folder}, and in {count} more folders.', others)
    else:
        words = _('A client can have it {what} in {folder}.')
    made = words.format(what=_joined(pieces), folder=visible_line(folder), count=others)
    # The git tool changes files as a write to the folder does (`switch`, `stash pop`), by the folder's trust.
    if trust == 'trusted' and (agent['reaches']['change'] or agent['reaches']['git']):
        made = f'{made} {_("In this folder it changes files without asking you.")}'
    if agent['reaches']['run']:
        made = f'{made} {_("A command that runs contained with the network off is not asked about.")}'
    return made


def new_words(new: dict, host_name: Callable[[str], str]) -> str:
    """What an agent has now that it was not allowed with (`agent.allowance.beyond`), by kind, `MOST_NEW` names at most."""
    wide, models = [], []
    for word in dict.fromkeys((*new['runs'], *new['models'])):
        host, model = model_entry(word)
        if host is None:
            wide.append(_('every model'))
        elif model is None:
            wide.append(_('every model of {0}').format(host_name(host)))
        else:
            models.append(_('{model} on {host}').format(model=plain(model), host=host_name(host)))
    skills = [plain(name) for name in new['skills'] if name != EVERY]
    left, more, pieces = MOST_NEW, 0, []

    def add(names: list, words: Callable[[int], str]) -> None:
        nonlocal left, more
        shown = names[:left]
        left, more = left - len(shown), more + len(names) - len(shown)
        if shown:
            pieces.append(words(len(shown)).format(names=', '.join(shown)))
    if new['subagents']:
        add([_('sub-agents')], lambda count: '{names}')
    add([plain(name) for name in new['tools']], lambda count: ngettext('the tool {names}', 'the tools {names}', count))
    add(wide, lambda count: '{names}')
    add(models, lambda count: ngettext('the model {names}', 'the models {names}', count))
    if EVERY in new['skills']:
        add([_('the skills switched on in Tureen')], lambda count: '{names}')
    add(skills, lambda count: ngettext('the skill {names}', 'the skills {names}', count))
    add([plain(name) for name in new['recipes']],
        lambda count: ngettext('the recipe {names}', 'the recipes {names}', count))
    if more:
        pieces.append(ngettext('{count} more', '{count} more', more).format(count=more))
    return _joined(pieces)


def state_words(entry: dict, host_name: Callable[[str], str]) -> Optional[str]:
    """Why clients cannot start the agent of an entry (of `agents/forClients`) now, or have nothing of its runs; None where
    they can."""
    state = entry['state']
    if state == WIDENED:
        return _('Changed since you allowed it: it now also has {what}. Clients cannot start it until you allow it '
                 'again.').format(what=new_words(entry['new'], host_name))
    if state == GONE:
        return _('This agent no longer exists.')
    if state == NOT_GRANTED:
        return _('{folder} is no longer granted to agents. Clients cannot start it until you grant the folder again or '
                 'choose another.').format(folder=visible_line(entry['missing']))
    if state == NO_LIMIT:
        return _('Its tool calls have no limit, so clients cannot start it. Set a limit for it, or for MCP clients, '
                 'first.')
    if state == NO_MODEL:
        return _('Its model is not among the models MCP clients may use, so its runs are refused. Add it under Models, '
                 'or choose another for the agent.')
    return None


def with_entry(entries: list, entry: dict, add: bool) -> list:
    """`entries` with `entry` in place of its agent's; where there is none, after them if `add`."""
    if any(held['agent'] == entry['agent'] for held in entries):
        return [entry if held['agent'] == entry['agent'] else held for held in entries]
    return [*entries, entry] if add else entries


def _words(*classes: str) -> Gtk.Label:
    return Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, visible=False, css_classes=list(classes))


def _say(label: Gtk.Label, words: Optional[str]) -> None:
    label.set_text(words or '')
    label.set_visible(bool(words))


class AllowDialog(Adw.Dialog):
    """An agent chosen for outside clients with its folders, or an entry's folders (`entry`); see the module.
    `allowed(entry)` is told what to write as Allow, or Save, is pressed. `show(agents, folders, entries)` puts in place
    what the page read, keeping what is chosen."""

    def __init__(self, allowed: Callable[[dict], None], entry: Optional[dict] = None, name: str = '') -> None:
        super().__init__(title=_('Allow an Agent') if entry is None else _('Edit {0}').format(name), content_width=520,
                         content_height=560)
        self.entry, self._allowed = entry, allowed
        self.closed = False
        self.agents: list = []  # those to choose from, or the entry's alone
        self.folders: list = []  # the granted folders
        self.paths: list = []  # the folders to choose from, as shown
        self.further: dict = {}  # a path -> its row's switch
        self.chosen: list = list(entry['folders']) if entry is not None else []  # the further folders switched on
        self._drawing = False
        header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        self.cancel_button = Gtk.Button(label=_('Cancel'))
        self.cancel_button.connect('clicked', lambda *_args: self.close())
        self.allow_button = Gtk.Button(label=_('Allow') if entry is None else _('Save'), sensitive=False,
                                       css_classes=['suggested-action'])
        self.allow_button.connect('clicked', lambda *_args: self.act())
        header.pack_start(self.cancel_button)
        header.pack_end(self.allow_button)
        self.choices = boxed(_('Agent and working folder'))
        self.agent_row = Adw.ComboRow(title=_('Agent'), use_markup=False, visible=entry is None)
        self.folder_row = Adw.ComboRow(title=_('Working Folder'), use_markup=False, subtitle_lines=0)
        self.choices.append(self.agent_row)
        self.choices.append(self.folder_row)
        self.further_heading = Gtk.Label(label=_('Further Folders'), xalign=0, css_classes=['heading'])
        self.further_list = boxed(_('Further Folders'))
        self.none = _words('dim-label')
        self.sentence = _words()
        self.bounds = _words('dim-label')
        _say(self.bounds, _('A client’s run is never without a limit of tool calls, works for {minutes} minutes at most, '
                            'and each client has one at a time.').format(minutes=MOST_MINUTES))
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12,
                       margin_start=12, margin_end=12)
        for widget in (self.none, self.choices, self.further_heading, self.further_list, self.sentence, self.bounds):
            body.append(widget)
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=body, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                                          vexpand=True))
        view.add_top_bar(header)
        self.set_child(view)
        self.agent_row.connect('notify::selected', lambda *_args: self._chose())
        self.folder_row.connect('notify::selected', lambda *_args: self._chose())
        self.connect('closed', lambda *_args: setattr(self, 'closed', True))

    @staticmethod
    def _picked(row, values: list):
        index = row.get_selected()
        return values[index] if index < len(values) else None

    @property
    def agent(self) -> Optional[dict]:
        """The agent chosen, as last read."""
        if self.entry is not None:
            return self.agents[0] if self.agents else None
        return self._picked(self.agent_row, self.agents)

    @property
    def folder(self) -> Optional[str]:
        return self._picked(self.folder_row, self.paths)

    def show(self, agents: list, folders: list, entries: list) -> None:
        if self.closed:
            return
        agent, folder = self.agent, self.folder or (self.entry['folder'] if self.entry is not None else None)
        held = {entry['agent'] for entry in entries}
        if self.entry is not None:
            choices = [each for each in agents if each['id'] == self.entry['agent']]
        else:
            choices = [each for each in agents if each['id'] not in held]
        own = [self.entry['folder'], *self.entry['folders']] if self.entry is not None else []
        paths = [each['path'] for each in folders]
        # A folder of the entry's inside a granted one is not itself in the list, and is as good.
        paths += [path for path in dict.fromkeys(own) if path not in paths and holder(folders, path) is not None]
        self._drawing = True
        try:
            if [each['name'] for each in choices] != [each['name'] for each in self.agents]:
                self.agent_row.set_model(Gtk.StringList.new([plain(each['name']) for each in choices]))
            if paths != self.paths:
                self.folder_row.set_model(Gtk.StringList.new([visible_line(path) for path in paths]))
            self.agents, self.folders, self.paths = choices, folders, paths
            ids = [each['id'] for each in choices]
            if agent is not None and agent['id'] in ids:
                self.agent_row.set_selected(ids.index(agent['id']))
            if folder in paths:
                self.folder_row.set_selected(paths.index(folder))
        finally:
            self._drawing = False
        _say(self.none, None if self.agents and self.paths else
             _('Grant a folder to agents first.') if self.agents else
             _('Every agent you saved is allowed already.') if agents and self.entry is None else
             _('This agent no longer exists.') if self.entry is not None else
             _('Save an agent in the Agents tab first.'))
        self._draw()

    def _chose(self) -> None:
        if not self._drawing:
            self._draw()

    def _trust(self, path: Optional[str]) -> Optional[str]:
        return (holder(self.folders, path) or {}).get('trust')

    def _draw(self) -> None:
        self._drawing = True
        try:
            others = [path for path in self.paths if path != self.folder]
            self.choices.set_visible(bool(self.agents and self.paths))
            self.further_list.remove_all()
            self.further = {}
            for path in others:
                row = Adw.SwitchRow(title=visible_line(path), use_markup=False, active=path in self.chosen,
                                    subtitle=trust_title(self._trust(path) or ''))
                row.connect('notify::active', lambda row, _property, path=path: self._switched(path, row.get_active()))
                self.further[path] = row
                self.further_list.append(row)
            shown = bool(self.agents and others)
            self.further_heading.set_visible(shown)
            self.further_list.set_visible(shown)
        finally:
            self._drawing = False
        self._sentence()

    def _switched(self, path: str, on: bool) -> None:
        if self._drawing:
            return
        self.chosen = [each for each in self.chosen if each != path] + ([path] if on else [])
        self._sentence()

    def others(self) -> list:
        """The further folders chosen, in the order listed."""
        return [path for path in self.further if path in self.chosen]

    def _sentence(self) -> None:
        agent, folder = self.agent, self.folder
        self.folder_row.set_subtitle(trust_title(self._trust(folder) or ''))
        ready = agent is not None and folder is not None
        _say(self.sentence, does_words(agent, folder, len(self.others()), self._trust(folder))
             if agent is not None and folder is not None else None)
        self.bounds.set_visible(ready)
        self.allow_button.set_sensitive(ready)

    def act(self) -> None:
        agent, folder = self.agent, self.folder
        if agent is None or folder is None or self.closed:
            return
        self._allowed({'agent': agent['id'], 'folder': folder, 'folders': self.others(), 'allowed': agent['allowed']})
        self.close()


class McpAgents(PageRead):
    """See the module."""
    setting = MCP_AGENTS

    def __init__(self, context) -> None:
        super().__init__(context)
        self.agents: Optional[list] = None  # every saved agent, as `agents/forClients` gave them; None until read
        self.entries: list = []
        self.folders: list = []
        self.rows: dict = {}  # an entry's agent's id -> its row
        self.again: dict = {}  # and its buttons: Allow Again, Edit…, Remove
        self.editors: dict = {}
        self.removers: dict = {}
        self.dialog: Optional[AllowDialog] = None
        self.list = boxed(_('Agents MCP clients may start'))
        self.list.set_visible(False)
        self.allow_button = Gtk.Button(label=_('Allow an Agent…'), halign=Gtk.Align.START, sensitive=False)
        self.allow_button.connect('clicked', lambda *_args: self._open(None))
        self.row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for widget in (self.list, self.allow_button, self.notice):
            self.row.append(widget)
        self._disconnect = [self.directory.connect('settings', self._settings),
                            self.directory.connect('roles', self._roles),
                            *(self.directory.connect(signal, lambda *_args: self.refresh())
                              for signal in ('agents', 'folders', 'recipes', 'tools', 'hosts'))]
        self.refresh()

    @property
    def loaded(self) -> bool:
        return self.agents is not None

    def _read(self):
        return self.engine.agents_for_clients(), self.engine.list_folders()['folders']

    def _settings(self, keys) -> None:
        if {MCP_AGENTS, MAX_TOOL_CALLS} & set(keys or ()):
            self.refresh()

    def _roles(self, _roles=(), profiles=()) -> None:
        if PROFILE in (profiles or ()):  # the models clients may use
            self.refresh()

    def _show(self, found) -> None:
        listed, self.folders = found
        self.agents, self.entries = listed['agents'], listed['entries']
        self._draw()
        if self.dialog is not None:
            self.dialog.show(self.agents, self.folders, self.entries)

    def _host_name(self, host_id: str) -> str:
        return plain((self.directory.host(host_id) or {}).get('name') or host_id)

    def _agent(self, agent_id: str) -> Optional[dict]:
        return next((each for each in self.agents or () if each['id'] == agent_id), None)

    def _draw(self) -> None:
        self.list.remove_all()
        self.rows, self.again, self.editors, self.removers = {}, {}, {}, {}
        for entry in self.entries:
            self._entry(entry)
        self.list.set_visible(bool(self.entries))
        self.allow_button.set_sensitive(True)

    def _entry(self, entry: dict) -> None:
        agent_id, agent = entry['agent'], self._agent(entry['agent'])
        name = plain(agent['name']) if agent is not None else _('Agent')
        warning = state_words(entry, self._host_name)
        if warning is None and agent is not None:
            trust = (holder(self.folders, entry['folder']) or {}).get('trust')
            said = does_words(agent, entry['folder'], len(entry['folders']), trust)
        else:
            said = warning or ''
        row = Adw.ActionRow(title=name, subtitle=said, use_markup=False, subtitle_lines=0)
        if warning is not None:
            row.add_prefix(Gtk.Image(icon_name='dialog-warning-symbolic', css_classes=['warning'],
                                     accessible_role=Gtk.AccessibleRole.PRESENTATION))
        if entry['state'] == WIDENED and agent is not None:
            again = Gtk.Button(label=_('Allow Again'), valign=Gtk.Align.CENTER)
            again.connect('clicked', lambda _button: self._write_entry(self._made(entry, agent), False))
            row.add_suffix(again)
            self.again[agent_id] = again
        edit = Gtk.Button(label=_('Edit…'), valign=Gtk.Align.CENTER, css_classes=['flat'], sensitive=agent is not None)
        edit.update_property([Gtk.AccessibleProperty.LABEL], [_('Edit {0}').format(name)])
        edit.connect('clicked', lambda _button: self._open(entry))
        remove = Gtk.Button(icon_name='list-remove-symbolic', tooltip_text=_('Remove'), valign=Gtk.Align.CENTER,
                            css_classes=['flat'])
        remove.update_property([Gtk.AccessibleProperty.LABEL], [_('Remove {0}').format(name)])
        remove.connect('clicked', lambda _button: self._change(
            lambda entries: [held for held in entries if held['agent'] != agent_id]))
        row.add_suffix(edit)
        row.add_suffix(remove)
        self.rows[agent_id], self.editors[agent_id], self.removers[agent_id] = row, edit, remove
        self.list.append(row)

    @staticmethod
    def _made(entry: dict, agent: dict) -> dict:
        return {'agent': agent['id'], 'folder': entry['folder'], 'folders': list(entry['folders']),
                'allowed': agent['allowed']}

    def _open(self, entry: Optional[dict]) -> None:
        if self.agents is None or self.closed or (self.dialog is not None and not self.dialog.closed):
            return
        agent = self._agent(entry['agent']) if entry is not None else None
        self.dialog = AllowDialog(lambda made: self._write_entry(made, entry is None), entry,
                                  plain(agent['name']) if agent is not None else '')
        self.dialog.show(self.agents, self.folders, self.entries)
        self.dialog.present(self.row)

    def _write_entry(self, entry: dict, add: bool) -> None:
        self._change(lambda entries: with_entry(entries, entry, add))

    def _change(self, change: Callable[[list], list]) -> None:
        """Write the setting as `change` makes it of what is stored just before, on the lane (see the module)."""
        engine = self.engine

        def job():
            held = engine.get_settings({'keys': [MCP_AGENTS]})['values'][MCP_AGENTS]['value'] or []
            made = change(held)
            if made != held:
                engine.set_setting({'key': MCP_AGENTS, 'value': made})
        self._write(job)

    def close(self) -> None:
        super().close()
        if self.dialog is not None and not self.dialog.closed:
            self.dialog.force_close()


__all__ = ['AllowDialog', 'McpAgents', 'does_words', 'new_words', 'state_words', 'with_entry']
