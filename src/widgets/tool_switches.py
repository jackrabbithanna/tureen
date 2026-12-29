"""A switch for each tool, in a list box: the chat's options panel, the agent tab, and the pages of MCP clients and
servers share it.

`tools` is the list `tools/list` gives (as the directory keeps it; None until it is read), `switches` a row for each,
and `names` the names switched on, in the order chosen. A name the list does not have is dropped, silently, once the
list is read; before that the names are kept as given. `changed()` is called when the person switches one, not when
the names are set from a draft or a run.

Tureen's own tools are a row each. An outside MCP server's tools (those with `outside`, step 6) are grouped by server
in a row that opens (`groups`), the servers sorted by name: its heading has the server's name, how many of its tools
are chosen, and a switch for all of them (`server_switches`); each tool has its row inside. None is on to begin with.
In a chat (`chat`), a tool its server does not mark read-only is listed and cannot be turned on, with the reason
(decision 2 of step 6). Over `limit` outside tools chosen (`mcp_client.max_tools`), a row at the top says how many
are chosen and that the model will search among them (`over`): a run then starts with `find_tools` in their place
(WP-160).

The agent tab draws its tools flat (`flat`, a box under the list, step 11, WP-268): each group is a heading and a
list of its own (`ToolGroup`), nothing opens; the file tools the tab names (`files`) are a group of their own, Files
and Commands, whose one switch (`files_switch`) is on while any of them is, turns every one of them off, and on; and
`filter(words)` shows only the rows whose title holds the words, as it does for a chat's list, whose servers' rows
with one shown open meanwhile.

`AgentSwitches` is the agent tab's switches of the tools of sub-agents, in its Sub-agents panel (WP-262): one switch
for the five (`presets.AGENT_TOOLS`), their titles in its subtitle; and under a heading, while that switch is on, a
switch for each saved prompt recipe the session's sub-agents may run (`agentRecipes`), one that cannot run under the
session listed and not to be turned on, with why (`recipe.unfit_words`). The agent's plan's switch is a group
of its own on the Tools panel (`plan_page`, WP-413).
"""
from gettext import gettext as _
from typing import Any, Callable, Dict, List, Optional

from gi.repository import Adw, Gtk, Pango

from ..agent.presets import AGENT_TOOLS


def outside(tool: dict) -> Optional[dict]:
    """An outside server's tool's `outside` (`{serverId, server, tool, readOnly}`), or None for Tureen's own."""
    found = tool.get('outside')
    return found if isinstance(found, dict) else None


def boxed(name: str) -> Gtk.ListBox:
    """A boxed list, named for a screen reader."""
    made = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'])
    made.update_property([Gtk.AccessibleProperty.LABEL], [name])
    return made


def _clear(container: Gtk.Widget) -> None:
    child = container.get_first_child()
    while child is not None:
        following = child.get_next_sibling()
        container.remove(child)
        child = following


class ToolGroup(Gtk.Box):
    """A group of tools drawn flat (the agent tab's): a heading with its name, how many of its tools are chosen and
    its switch, over a list of its tools' rows. It says what a server's `Adw.ExpanderRow` says elsewhere."""

    def __init__(self, title: str, switch: Gtk.Switch) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        head = Gtk.Box(spacing=12)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        self.title = Gtk.Label(label=title, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                               css_classes=['heading'])
        self.subtitle = Gtk.Label(xalign=0, wrap=True, css_classes=['dim-label', 'caption'], visible=False)
        words.append(self.title)
        words.append(self.subtitle)
        head.append(words)
        switch.set_valign(Gtk.Align.CENTER)
        head.append(switch)
        self.append(head)
        self.list = boxed(title)
        self.append(self.list)
        self.rows: List[Adw.SwitchRow] = []

    def get_title(self) -> str:
        return self.title.get_text()

    def get_subtitle(self) -> str:
        return self.subtitle.get_text()

    def set_subtitle(self, words: str) -> None:
        self.subtitle.set_text(words)
        self.subtitle.set_visible(bool(words))

    def add_row(self, row: Adw.SwitchRow) -> None:
        self.rows.append(row)
        self.list.append(row)


class ToolSwitches:
    def __init__(self, listbox: Gtk.ListBox, changed: Callable[[], Any], chat: bool = False,
                 flat: Optional[Gtk.Box] = None):
        self.list = listbox
        self.changed = changed
        self.chat = chat
        # The agent tab's form: its groups drawn flat in this box, under the list (see the module).
        self.flat = flat
        self.limit: Optional[int] = None
        self.tools: Optional[List[Dict[str, Any]]] = None
        self.switches: Dict[str, Adw.SwitchRow] = {}
        self.groups: Dict[str, Any] = {}  # a server's id -> its Adw.ExpanderRow, or its ToolGroup drawn flat
        self.server_switches: Dict[str, Gtk.Switch] = {}
        self.names: List[str] = []
        self.restoring = False
        self.over_row: Optional[Adw.ActionRow] = None
        self.expanded: set = set()  # the servers whose group is open, kept as the list is read again
        # The file tools, in the flat form a group of their own, and its group and switch; None where it has none.
        self.files: List[str] = []
        self.files_group: Optional[ToolGroup] = None
        self.files_switch: Optional[Gtk.Switch] = None
        self.words = ''  # the words the rows are filtered by (`filter`)
        self._opened: Optional[set] = None  # a chat's servers whose row was open before words were written

    def set_tool_list(self, tools, limit: Optional[int] = None, files=()):
        """A switch for each tool of `tools`, on as `names` says; None while the list is not read. `limit`, the most
        outside tools a run may have, where known; `files`, the names of the file tools, a group of their own in the
        flat form."""
        self.limit = limit
        self.tools = list(tools) if tools is not None else None
        self.files = list(files)
        # Each server's group opens as it was before the list is read again.
        self.expanded = {server_id for server_id, group in self.groups.items()
                         if isinstance(group, Adw.ExpanderRow) and (
                             group.get_expanded() if self._opened is None else server_id in self._opened)} | \
            (self.expanded - set(self.groups))
        _clear(self.list)
        if self.flat is not None:
            _clear(self.flat)
        self.switches, self.groups, self.server_switches = {}, {}, {}
        self.files_group = self.files_switch = None
        self.over_row = None
        if limit is not None:
            self.over_row = Adw.ActionRow(use_markup=False, title_lines=0, activatable=False, visible=False)
            self.list.append(self.over_row)
        servers: Dict[str, list] = {}
        filed = []
        for tool in self.tools or ():
            found = outside(tool)
            if found is not None:
                servers.setdefault(found.get('serverId') or '', []).append(tool)
            elif self.flat is not None and tool['name'] in self.files:
                filed.append(tool)
            else:
                self.list.append(self._row(tool))
        if filed and self.flat is not None:
            self.files_switch = Gtk.Switch()
            self.files_switch.update_property([Gtk.AccessibleProperty.LABEL], [_('Files and Commands')])
            self.files_switch.connect('notify::active', self._files_switched)
            self.files_group = ToolGroup(_('Files and Commands'), self.files_switch)
            for tool in filed:
                self.files_group.add_row(self._row(tool))
            self.flat.append(self.files_group)
        for server_id, listed in sorted(servers.items(), key=lambda item: (
                str((outside(item[1][0]) or {}).get('server') or '').casefold(), item[0])):
            group = self._group(server_id, listed)
            if self.flat is not None:
                self.flat.append(group)
            else:
                self.list.append(group)
        if self.tools is not None:
            self.names = [name for name in self.names if name in self.switches and self.can(name)]
        self._count()
        if self.flat is None and self.words.strip():
            self._filter_opening()

    def _row(self, tool: dict) -> Adw.SwitchRow:
        row = Adw.SwitchRow(title=tool['title'], use_markup=False, title_lines=2,
                            tooltip_text=tool.get('description') or None)
        if not self._allowed(tool):
            row.set_subtitle(_('Only in an agent run: its server does not mark it read-only.'))
            row.set_sensitive(False)
        row.set_active(tool['name'] in self.names and self._allowed(tool))
        row.connect('notify::active', self._switched, tool['name'])
        self.switches[tool['name']] = row
        return row

    def _group(self, server_id: str, listed: list) -> Gtk.Widget:
        name = str((outside(listed[0]) or {}).get('server') or server_id)
        switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        switch.update_property([Gtk.AccessibleProperty.LABEL], [_('Every tool of {0}').format(name)])
        switch.connect('notify::active', self._server_switched, server_id)
        group: Any
        if self.flat is not None:
            group = ToolGroup(name, switch)
        else:
            group = Adw.ExpanderRow(title=name, use_markup=False)
            group.add_suffix(switch)
            group.set_expanded(server_id in self.expanded)
        for tool in listed:
            group.add_row(self._row(tool))
        self.groups[server_id] = group
        self.server_switches[server_id] = switch
        return group

    def _allowed(self, tool: Optional[dict]) -> bool:
        """Whether the tool may be turned on here: in a chat, an outside tool only where its server marks it
        read-only."""
        found = outside(tool) if tool is not None else None
        return not (self.chat and found is not None and not found.get('readOnly'))

    def tool(self, name: str) -> Optional[dict]:
        return next((tool for tool in self.tools or () if tool['name'] == name), None)

    def can(self, name: str) -> bool:
        return self._allowed(self.tool(name))

    def set_names(self, names):
        """Switch on `names` and no other; before the list is read they are kept as given."""
        wanted = [name for name in names if isinstance(name, str)]
        if self.tools is not None:
            wanted = [name for name in wanted if name in self.switches and self.can(name)]
        self.names = list(dict.fromkeys(wanted))
        restoring, self.restoring = self.restoring, True
        try:
            for name, row in self.switches.items():
                row.set_active(name in self.names)
        finally:
            self.restoring = restoring
        self._count()

    def _switched(self, row, _spec, name):
        if row.get_active() and name not in self.names:
            self.names.append(name)
        elif not row.get_active() and name in self.names:
            self.names.remove(name)
        self._count()
        if not self.restoring:
            self.changed()

    def _server_switched(self, switch, _spec, server_id):
        if self.restoring:
            return
        self._switch_all(switch.get_active(), [tool['name'] for tool in self.tools or ()
                                               if (outside(tool) or {}).get('serverId') == server_id
                                               and self._allowed(tool)])

    def _files_switched(self, switch, _spec):
        if not self.restoring:
            self._switch_all(switch.get_active(), [name for name in self.files if name in self.switches])

    def _switch_all(self, active: bool, names: list) -> None:
        """The heading of a group switched: each of its tools `names` switched the same."""
        restoring, self.restoring = self.restoring, True
        try:
            for name in names:
                self.switches[name].set_active(active)
        finally:
            self.restoring = restoring
        self._count()
        self.changed()

    def files_on(self) -> list:
        """The file tools switched on."""
        return [name for name in self.on() if name in self.files]

    def _count(self):
        """Each server's heading: how many of its tools are chosen, and its switch on when all it may have are; the
        file tools' heading, its switch on while any is; and the row that says the limit is passed."""
        restoring, self.restoring = self.restoring, True
        try:
            for server_id, group in self.groups.items():
                listed = [tool for tool in self.tools or () if (outside(tool) or {}).get('serverId') == server_id]
                on = [tool for tool in listed if tool['name'] in self.names]
                group.set_subtitle(_('{on} of {total} chosen').format(on=len(on), total=len(listed)))
                allowed = [tool for tool in listed if self._allowed(tool)]
                switch = self.server_switches[server_id]
                switch.set_sensitive(bool(allowed))
                switch.set_active(bool(allowed) and len(on) == len(allowed))
            if self.files_group is not None and self.files_switch is not None:
                on = self.files_on()
                self.files_group.set_subtitle(_('{on} of {total} chosen').format(on=len(on),
                                                                                total=len(self.files_group.rows)))
                self.files_switch.set_active(bool(on))
        finally:
            self.restoring = restoring
        over = self.over()
        if self.over_row is not None:
            self.over_row.set_visible(over is not None)
            if over is not None:
                self.over_row.set_title(_('Tools of outside servers chosen: {0}. With more than {1}, the model is not '
                                          'sent them all: it searches among them for the ones it needs.').format(*over))
        self._filter()

    def filter(self, words: str) -> None:
        """Show only the rows whose title holds `words` (all of them for none), and the groups with one shown."""
        self.words = words
        if self.flat is None:
            self._filter_opening()
        else:
            self._filter()

    def _filter_opening(self) -> None:
        """The rows of a list whose servers' rows open, shown as `words` says: a server's with one shown, open while there
        are words, and then as it was."""
        wanted = self.words.strip().casefold()
        if wanted and self._opened is None:
            self._opened = {server_id for server_id, group in self.groups.items() if group.get_expanded()}
        for row in self.switches.values():
            row.set_visible(not wanted or wanted in (row.get_title() or '').casefold())
        for server_id, group in self.groups.items():
            shown = any(self.switches[tool['name']].get_visible() for tool in self.tools or ()
                        if (outside(tool) or {}).get('serverId') == server_id)
            group.set_visible(shown)
            group.set_expanded(shown if wanted else server_id in (self._opened or ()))
        if not wanted:
            self._opened = None

    def _filter(self) -> None:
        """The flat form's rows shown as `words` says, each group with one shown, and the list while it shows a row."""
        if self.flat is None:
            return
        wanted = self.words.strip().casefold()
        for row in self.switches.values():
            row.set_visible(not wanted or wanted in (row.get_title() or '').casefold())
        for group in [*self.groups.values(), *([self.files_group] if self.files_group is not None else [])]:
            group.set_visible(any(row.get_visible() for row in group.rows))
        shown = self.over_row is not None and self.over_row.get_visible()
        self.list.set_visible(shown or any(row.get_visible() for row in self.switches.values()
                                           if row.get_parent() is self.list))

    def outside_on(self) -> list:
        """The outside tools switched on."""
        return [name for name in self.on() if outside(self.tool(name) or {}) is not None]

    def over(self) -> Optional[tuple]:
        """(how many outside tools are chosen, how many a run sends the model) when they are more; else None."""
        chosen = len(self.outside_on())
        return (chosen, self.limit) if self.limit is not None and chosen > self.limit else None

    def on(self):
        """The names switched on, in the list's order."""
        return [tool['name'] for tool in self.tools or () if tool['name'] in self.names]

    def unread(self):
        """Whether names are switched on while the list is not read: what is sent now would go without them."""
        return self.tools is None and bool(self.names)


def agent_titles() -> dict:
    """The titles of the tools of sub-agents, by name: those their tools have (`agent.subagents`), which no list of
    tools gives, `tools/list` never naming them."""
    return {'spawn_agent': _('Start a Sub-agent'), 'wait_agent': _('Wait for Sub-agents'),
            'send_input': _('Send to a Sub-agent'), 'close_agent': _('Close a Sub-agent'),
            'list_agents': _('List Sub-agents')}


class AgentSwitches:
    """The tools of sub-agents, drawn in `box` (the agent tab's Sub-agents panel); `changed()` called when the person
    switches the tools of sub-agents or a recipe, not when they are set. `recipes`
    the saved prompt recipes listed, each `(id, name, description, why)`, `why` None for one that can run, else why
    not; `chosen` the ids of those switched on, kept as given while the recipes are not read (None)."""

    def __init__(self, box: Gtk.Box, changed: Callable[[], Any]):
        self.changed = changed
        self.restoring = False
        self.list = boxed(_('Sub-agents'))
        # The five go together: one switch, their titles under its words.
        titles = agent_titles()
        self.titles = [titles[name] for name in AGENT_TOOLS]
        self.switch = Adw.SwitchRow(title=_('Sub-agents'), use_markup=False, title_lines=2, subtitle_lines=0,
                                    subtitle='\n'.join([_('The agent may start other agents and give them work.'),
                                                        ' · '.join(self.titles)]))
        self.switch.connect('notify::active', self._switched)
        self.list.append(self.switch)
        box.append(self.list)
        self.recipes: Optional[list] = None
        self.chosen: List[str] = []
        self.recipe_switches: Dict[str, Adw.SwitchRow] = {}
        # The recipes, under their heading, shown while the tools of sub-agents are on.
        self.recipes_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self.recipes_box.append(Gtk.Label(label=_('Recipes sub-agents may run'), xalign=0, wrap=True,
                                          css_classes=['heading']))
        self.recipes_list = boxed(_('Recipes sub-agents may run'))
        self.recipes_box.append(self.recipes_list)
        box.append(self.recipes_box)

    def on(self) -> bool:
        return self.switch.get_active()

    def set_on(self, on: bool) -> None:
        restoring, self.restoring = self.restoring, True
        try:
            self.switch.set_active(on)
        finally:
            self.restoring = restoring
        self._show()

    def set_recipes(self, recipes: Optional[list]) -> None:
        """The saved prompt recipes, each `(id, name, description, why)`; None while not read."""
        if recipes == self.recipes:
            return
        _clear(self.recipes_list)
        self.recipe_switches = {}
        self.recipes = list(recipes) if recipes is not None else None
        for recipe_id, name, description, why in self.recipes or ():
            row = Adw.SwitchRow(title=name, use_markup=False, title_lines=2,
                                subtitle=why or description or '')
            row.set_sensitive(why is None)
            row.set_active(why is None and recipe_id in self.chosen)
            row.connect('notify::active', self._recipe_switched, recipe_id)
            self.recipe_switches[recipe_id] = row
            self.recipes_list.append(row)
        if self.recipes is not None:
            self.chosen = [recipe_id for recipe_id in self.chosen if self._can(recipe_id)]
        self._show()

    def _can(self, recipe_id: str) -> bool:
        return any(found[0] == recipe_id and found[3] is None for found in self.recipes or ())

    def set_chosen(self, ids) -> None:
        wanted = [recipe_id for recipe_id in ids or () if isinstance(recipe_id, str)]
        if self.recipes is not None:
            wanted = [recipe_id for recipe_id in wanted if self._can(recipe_id)]
        self.chosen = list(dict.fromkeys(wanted))
        restoring, self.restoring = self.restoring, True
        try:
            for recipe_id, row in self.recipe_switches.items():
                row.set_active(recipe_id in self.chosen)
        finally:
            self.restoring = restoring

    def recipe_ids(self) -> list:
        """The recipes switched on, in the list's order; as given while the list is not read."""
        if self.recipes is None:
            return list(self.chosen)
        return [found[0] for found in self.recipes if found[0] in self.chosen]

    def _show(self) -> None:
        """The recipes listed only while the tools of sub-agents are on."""
        on = self.on()
        self.recipes_box.set_visible(on and bool(self.recipe_switches))
        for row in self.recipe_switches.values():
            row.set_visible(on)

    def _switched(self, *_args) -> None:
        self._show()
        if not self.restoring:
            self.changed()

    def _recipe_switched(self, row, _spec, recipe_id) -> None:
        if row.get_active() and recipe_id not in self.chosen:
            self.chosen.append(recipe_id)
        elif not row.get_active() and recipe_id in self.chosen:
            self.chosen.remove(recipe_id)
        if not self.restoring:
            self.changed()
