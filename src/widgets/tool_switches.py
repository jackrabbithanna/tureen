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
"""
from gettext import gettext as _
from typing import Any, Callable, Dict, List, Optional

from gi.repository import Adw, Gtk


def outside(tool: dict) -> Optional[dict]:
    """An outside server's tool's `outside` (`{serverId, server, tool, readOnly}`), or None for Tureen's own."""
    found = tool.get('outside')
    return found if isinstance(found, dict) else None


class ToolSwitches:
    def __init__(self, listbox: Gtk.ListBox, changed: Callable[[], Any], chat: bool = False):
        self.list = listbox
        self.changed = changed
        self.chat = chat
        self.limit: Optional[int] = None
        self.tools: Optional[List[Dict[str, Any]]] = None
        self.switches: Dict[str, Adw.SwitchRow] = {}
        self.groups: Dict[str, Adw.ExpanderRow] = {}
        self.server_switches: Dict[str, Gtk.Switch] = {}
        self.names: List[str] = []
        self.restoring = False
        self.over_row: Optional[Adw.ActionRow] = None
        self.expanded: set = set()  # the servers whose group is open, kept as the list is read again

    def set_tool_list(self, tools, limit: Optional[int] = None):
        """A switch for each tool of `tools`, on as `names` says; None while the list is not read. `limit`, the most
        outside tools a run may have, where known."""
        self.limit = limit
        self.tools = list(tools) if tools is not None else None
        # Each server's group opens as it was before the list is read again.
        self.expanded = {server_id for server_id, group in self.groups.items() if group.get_expanded()} | \
            (self.expanded - set(self.groups))
        child = self.list.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.list.remove(child)
            child = following
        self.switches, self.groups, self.server_switches = {}, {}, {}
        self.over_row = None
        if limit is not None:
            self.over_row = Adw.ActionRow(use_markup=False, title_lines=0, activatable=False, visible=False)
            self.list.append(self.over_row)
        servers: Dict[str, list] = {}
        for tool in self.tools or ():
            found = outside(tool)
            if found is None:
                self.list.append(self._row(tool))
            else:
                servers.setdefault(found.get('serverId') or '', []).append(tool)
        for server_id, listed in sorted(servers.items(), key=lambda item: (
                str((outside(item[1][0]) or {}).get('server') or '').casefold(), item[0])):
            self.list.append(self._group(server_id, listed))
        if self.tools is not None:
            self.names = [name for name in self.names if name in self.switches and self.can(name)]
        self._count()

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

    def _group(self, server_id: str, listed: list) -> Adw.ExpanderRow:
        name = str((outside(listed[0]) or {}).get('server') or server_id)
        group = Adw.ExpanderRow(title=name, use_markup=False)
        switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        switch.update_property([Gtk.AccessibleProperty.LABEL], [_('Every tool of {0}').format(name)])
        switch.connect('notify::active', self._server_switched, server_id)
        group.add_suffix(switch)
        for tool in listed:
            group.add_row(self._row(tool))
        group.set_expanded(server_id in self.expanded)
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
        names = [tool['name'] for tool in self.tools or ()
                 if (outside(tool) or {}).get('serverId') == server_id and self._allowed(tool)]
        active = switch.get_active()  # read once: each tool switched redraws the heading's switch
        restoring, self.restoring = self.restoring, True
        try:
            for name in names:
                self.switches[name].set_active(active)
        finally:
            self.restoring = restoring
        self._count()
        self.changed()

    def _count(self):
        """Each server's heading: how many of its tools are chosen, and its switch on when all it may have are; and
        the row that says the limit is passed."""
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
        finally:
            self.restoring = restoring
        over = self.over()
        if self.over_row is not None:
            self.over_row.set_visible(over is not None)
            if over is not None:
                self.over_row.set_title(_('Tools of outside servers chosen: {0}. With more than {1}, the model is not '
                                          'sent them all: it searches among them for the ones it needs.').format(*over))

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
