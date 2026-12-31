"""A switch for each tool, in a list box: the chat's options panel, the agent tab, and the pages of MCP clients and
servers share it.

`tools` is the list `tools/list` gives (as the directory keeps it; None until it is read), `switches` a row for each,
and `names` the names switched on, in the order chosen. A name the list does not have is dropped, silently, once the
list is read; before that the names are kept as given. `changed()` is called when the person switches one, not when
the names are set from a draft or a run.

Tureen's own tools are a row each. An outside MCP server's tools (those with `outside`, step 6) are grouped by server
in a row that opens (`groups`), the servers sorted by name: its heading has the server's name, how many of its tools
are chosen, and a switch for all of them (`server_switches`); each tool has its row inside. None is on to begin with.
In a chat (`chat`), a tool a chat may not use (`tools.types.chat_use`) is listed and cannot be turned on, with the reason
(decision 2 of step 6), and one the person trusts for chats says so (WP-463). Where the person could trust one, its server's
group begins with a row, "Review Tools…" (`review_rows`), that opens the server's page in Preferences at its tools, by the
window's action. A server's heading there counts what a chat can choose, and how many more there are in Agents
(WP-462), and where a chat can choose none it says why and has no switch. One check, `_allowed`, decides the switch, the
heading's count and `choosable`, by which the composer counts its tools; a search changes none of them. Over `limit`
outside tools chosen (`mcp_client.max_tools`), a row at the top says how many are chosen and that the model will search
among them (`over`): a run then starts with `find_tools` in their place (WP-160).

The agent tab draws its groups under the list (`flat`, a box; step 11, WP-268), each a heading and a list of its own
(`ToolGroup`): the file tools the tab names (`files`) are one, Files and Commands, always open, whose one switch
(`files_switch`) is on while any of them is, turns every one of them off, and on; and each server's is one, which folds
(WP-458).

A server's group is folded at first, in either form. One the person opened is open again as the list is read again
(`expanded`, for as long as this lives; a server the list no longer has is forgotten); to open or fold one switches no
tool and calls no `changed`. `filter(words)` shows only the rows whose title holds the words, a server's group with one
shown open meanwhile, and as it was once the words are gone.

`AgentSwitches` is the agent tab's switches of the tools of sub-agents, in its Sub-agents panel (WP-262): one switch
for the five (`presets.AGENT_TOOLS`), their titles in its subtitle; and under a heading, while that switch is on, a
switch for each saved prompt recipe the session's sub-agents may run (`agentRecipes`), one that cannot run under the
session listed and not to be turned on, with why (`recipe.unfit_words`). The agent's plan's switch is a group
of its own on the Plan panel (`plan_page`, WP-426).
"""
from gettext import gettext as _, ngettext
from typing import Any, Callable, Dict, List, Optional

from gi.repository import Adw, GLib, Gtk, Pango

from ..agent.presets import AGENT_TOOLS
from ..tools.types import TRUSTED, UNMARKED, chat_may_choose

# The window's action that opens Preferences at an outside server's tools, by its id (`timeline.SERVER_TOOLS`).
REVIEW = 'win.server_tools'


def outside(tool: dict) -> Optional[dict]:
    """An outside server's tool's `outside` (`{serverId, server, tool, readOnly, chat}`), or None for Tureen's own."""
    found = tool.get('outside')
    return found if isinstance(found, dict) else None


def agents_only_words(count: int) -> str:
    """Why a chat can use none of a server's `count` tools, and where they can be used."""
    return ngettext('The server hasn’t marked this tool read-only. You can use it in Agents.',
                    'The server hasn’t marked these tools read-only. You can use them in Agents.', count)


def review_words(count: int) -> str:
    """The same where the person may trust one of them for chats."""
    return ngettext('The server hasn’t marked this tool read-only. Review it for chats or use it in Agents.',
                    'The server hasn’t marked these tools read-only. Review them for chats or use them in Agents.', count)


def trusted_words() -> str:
    return _('Trusted by you for chats')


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


class Heading(Gtk.Expander):
    """A heading that folds what is under it, as high as its words need on several lines: GTK's own asks for the height of
    one line whatever its width, and what follows would lie over the rest."""

    def do_get_request_mode(self) -> Gtk.SizeRequestMode:
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH


class ToolGroup(Gtk.Box):
    """A group of tools in the agent tab: a heading with its name, how many of its tools are chosen and its switch, over
    a list of its tools' rows. It says what a server's `Adw.ExpanderRow` says elsewhere, and with `folds` it is folded
    and opened as that is (`get_expanded`, `set_expanded`): by its words, an arrow before them, never by its switch."""

    def __init__(self, title: str, switch: Gtk.Switch, folds: bool = False) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        head = Gtk.Box(spacing=12)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        self.title = Gtk.Label(label=title, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                               css_classes=['heading'])
        self.subtitle = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                  css_classes=['dim-label', 'caption'], visible=False)
        words.append(self.title)
        words.append(self.subtitle)
        self.heading: Optional[Heading] = None  # what is pressed to open the group; None for one that is always open
        if folds:
            self.heading = Heading(label_widget=words, hexpand=True, valign=Gtk.Align.CENTER)
            self.heading.update_property([Gtk.AccessibleProperty.LABEL], [title])
            self.heading.connect('notify::expanded', self._folded)
        head.append(self.heading if self.heading is not None else words)
        switch.set_valign(Gtk.Align.CENTER)
        head.append(switch)
        self.append(head)
        self.list = boxed(title)
        self.list.set_visible(not folds)
        self.append(self.list)
        self.rows: List[Adw.SwitchRow] = []

    def get_title(self) -> str:
        return self.title.get_text()

    def get_subtitle(self) -> str:
        return self.subtitle.get_text()

    def set_subtitle(self, words: str) -> None:
        self.subtitle.set_text(words)
        self.subtitle.set_visible(bool(words))
        if self.heading is not None:
            self.heading.update_property([Gtk.AccessibleProperty.DESCRIPTION], [words])

    def get_expanded(self) -> bool:
        return self.heading is None or self.heading.get_expanded()

    def set_expanded(self, expanded: bool) -> None:
        if self.heading is not None:
            self.heading.set_expanded(expanded)

    def _folded(self, heading: Heading, _spec) -> None:
        """The list out of sight, and out of the keyboard's and a screen reader's reach, while the group is folded; the
        focus of a row in it goes to the heading."""
        root = self.get_root()
        focus = root.get_focus() if isinstance(root, Gtk.Window) else None
        if not heading.get_expanded() and focus is not None and focus.is_ancestor(self.list):
            heading.grab_focus()
        self.list.set_visible(heading.get_expanded())

    def add_row(self, row: Adw.SwitchRow) -> None:
        self.rows.append(row)
        self.list.append(row)


class ToolSwitches:
    def __init__(self, listbox: Gtk.ListBox, changed: Callable[[], Any], chat: bool = False,
                 flat: Optional[Gtk.Box] = None):
        self.list = listbox
        self.changed = changed
        self.chat = chat
        # The agent tab's form: its groups drawn in this box, under the list (see the module).
        self.flat = flat
        self.limit: Optional[int] = None
        self.tools: Optional[List[Dict[str, Any]]] = None
        self.switches: Dict[str, Adw.SwitchRow] = {}
        self.groups: Dict[str, Any] = {}  # a server's id -> its Adw.ExpanderRow, or its ToolGroup in `flat`
        self.server_switches: Dict[str, Gtk.Switch] = {}  # none for a server with no tool that may be turned on here
        self.review_rows: Dict[str, Adw.ActionRow] = {}  # a server's id -> its row that opens Preferences, in a chat
        self.names: List[str] = []
        self.restoring = False
        self.over_row: Optional[Adw.ActionRow] = None
        self.expanded: set = set()  # the servers whose group is open, or was before words were written
        # The file tools, in the flat form a group of their own, and its group and switch; None where it has none.
        self.files: List[str] = []
        self.files_group: Optional[ToolGroup] = None
        self.files_switch: Optional[Gtk.Switch] = None
        self.words = ''  # the words the rows are filtered by (`filter`)
        self._searching = False  # whether the groups are open and folded as the words have them

    def set_tool_list(self, tools, limit: Optional[int] = None, files=()):
        """A switch for each tool of `tools`, on as `names` says; None while the list is not read. `limit`, the most
        outside tools a run may have, where known; `files`, the names of the file tools, a group of their own in the
        flat form."""
        self.limit = limit
        self.tools = list(tools) if tools is not None else None
        self.files = list(files)
        self._keep_expanded()
        held, held_row = self._let_go()
        _clear(self.list)
        if self.flat is not None:
            _clear(self.flat)
        self.switches, self.groups, self.server_switches, self.review_rows = {}, {}, {}, {}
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
        if self.tools is not None:
            self.expanded &= set(servers)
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
        if self.words.strip():
            self._filter()
        group = self.groups.get(held) if held is not None else None
        if isinstance(group, ToolGroup):
            if group.heading is not None:
                group.heading.grab_focus()
        elif group is not None:
            group.grab_focus()
        elif held_row in self.switches:
            self.switches[held_row].grab_focus()

    def _keep_expanded(self) -> None:
        """Which servers' groups are open, kept (`expanded`); while there are words, those that were before them stay."""
        if not self._searching:
            self.expanded = {server_id for server_id, group in self.groups.items() if group.get_expanded()} | \
                (self.expanded - set(self.groups))

    def _let_go(self) -> tuple:
        """The keyboard's focus taken off the rows and groups that are about to be removed (`plan_comment_list.emptied` says
        why): (the id of the server whose group had it, for its new heading; else the name of the tool whose row had it, or
        that stands over what had it)."""
        root = self.list.get_root()
        focus = root.get_focus() if isinstance(root, Gtk.Window) else None
        if focus is None or not any(focus.is_ancestor(box) for box in (self.list, self.flat) if box is not None):
            return None, None
        held = next((server_id for server_id, group in self.groups.items() if focus.is_ancestor(group)), None)
        names = {row: name for name, row in self.switches.items()}
        row: Any = focus if focus.get_parent() is self.list else focus.get_ancestor(Gtk.ListBoxRow)
        while row is not None and row not in names:
            row = row.get_prev_sibling()
        root.set_focus(None)
        return held, names.get(row)

    def _row(self, tool: dict) -> Adw.SwitchRow:
        row = Adw.SwitchRow(title=tool['title'], use_markup=False, title_lines=2,
                            tooltip_text=tool.get('description') or None)
        use = self._use(tool)
        if not self._allowed(tool):
            row.set_subtitle(_('Only in an agent run until you trust it for chats: its server does not mark it read-only.')
                             if use == UNMARKED else _('Only in an agent run: its server does not mark it read-only.'))
            row.set_sensitive(False)
        elif use == TRUSTED:
            row.set_subtitle(trusted_words())
        row.set_active(tool['name'] in self.names and self._allowed(tool))
        row.connect('notify::active', self._switched, tool['name'])
        self.switches[tool['name']] = row
        return row

    def _group(self, server_id: str, listed: list) -> Gtk.Widget:
        name = str((outside(listed[0]) or {}).get('server') or server_id)
        allowed = [tool for tool in listed if self._allowed(tool)]
        switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        words = _('Every tool of {0}') if len(allowed) == len(listed) else _('All chat tools from {0}')
        switch.update_property([Gtk.AccessibleProperty.LABEL], [words.format(name)])
        switch.connect('notify::active', self._server_switched, server_id)
        group: Any
        if self.flat is not None:
            group = ToolGroup(name, switch, folds=True)
        else:
            group = Adw.ExpanderRow(title=name, use_markup=False)
            if allowed:
                group.add_suffix(switch)
        group.set_expanded(server_id in self.expanded)
        if self._reviewable(listed):
            review = Adw.ActionRow(title=_('Review Tools…'), use_markup=False, activatable=True)
            review.add_suffix(Gtk.Image(icon_name='go-next-symbolic', accessible_role=Gtk.AccessibleRole.PRESENTATION))
            review.connect('activated', lambda row: row.activate_action(REVIEW, GLib.Variant('s', server_id)))
            group.add_row(review)
            self.review_rows[server_id] = review
        for tool in listed:
            group.add_row(self._row(tool))
        self.groups[server_id] = group
        if allowed:
            self.server_switches[server_id] = switch
        return group

    def _use(self, tool: dict) -> Optional[str]:
        """In a chat, whether it may use an outside tool, and why, as the engine says (`outside.chat`); None elsewhere."""
        return (outside(tool) or {}).get('chat') if self.chat else None

    def _reviewable(self, listed: list) -> bool:
        """Whether the person could trust one of these tools for chats."""
        return any(self._use(tool) == UNMARKED for tool in listed)

    def _allowed(self, tool: Optional[dict]) -> bool:
        """Whether the tool may be turned on here: in a chat, what a chat may choose (`tools.types.chat_may_choose`)."""
        return not self.chat or tool is None or chat_may_choose(tool)

    def tool(self, name: str) -> Optional[dict]:
        return next((tool for tool in self.tools or () if tool['name'] == name), None)

    def can(self, name: str) -> bool:
        return self._allowed(self.tool(name))

    def choosable(self) -> list:
        """The names of the tools listed that may be turned on here, on or off."""
        return [tool['name'] for tool in self.tools or () if self._allowed(tool)]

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
        """Each server's heading: how many of the tools it may have here are chosen, and its switch on when all are; the
        file tools' heading, its switch on while any is; and the row that says the limit is passed."""
        restoring, self.restoring = self.restoring, True
        try:
            for server_id, group in self.groups.items():
                listed = [tool for tool in self.tools or () if (outside(tool) or {}).get('serverId') == server_id]
                on = [tool for tool in listed if tool['name'] in self.names]
                allowed = [tool for tool in listed if self._allowed(tool)]
                if not allowed:
                    group.set_subtitle((review_words if self._reviewable(listed) else agents_only_words)(len(listed)))
                    continue
                if len(allowed) == len(listed):
                    group.set_subtitle(_('{on} of {total} chosen').format(on=len(on), total=len(listed)))
                else:
                    group.set_subtitle(_('{on} of {total} chosen for chat · {more} more in Agents').format(
                        on=len(on), total=len(allowed), more=len(listed) - len(allowed)))
                self.server_switches[server_id].set_active(len(on) == len(allowed))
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
        self._show_list()

    def filter(self, words: str) -> None:
        """Show only the rows whose title holds `words` (all of them for none), and the groups with one shown."""
        self.words = words
        self._filter()

    def _filter(self) -> None:
        """The rows and the groups shown as `words` says: a server's group with a row shown is open while there are words,
        and then as it was."""
        wanted = self.words.strip().casefold()
        if wanted:
            self._keep_expanded()
        for row in self.switches.values():
            row.set_visible(not wanted or wanted in (row.get_title() or '').casefold())
        for server_id, group in self.groups.items():
            shown = any(self.switches[tool['name']].get_visible() for tool in self.tools or ()
                        if (outside(tool) or {}).get('serverId') == server_id)
            group.set_visible(shown)
            if wanted or self._searching:
                group.set_expanded(shown if wanted else server_id in self.expanded)
        self._searching = bool(wanted)
        if self.files_group is not None:
            self.files_group.set_visible(any(row.get_visible() for row in self.files_group.rows))
        self._show_list()

    def _show_list(self) -> None:
        """Over the groups of `flat`, the list only while it shows a row."""
        if self.flat is None:
            return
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
