"""A switch for each of Tureen's tools, in a list box: the chat's options panel and the agent tab share it.

`tools` is the list `tools/list` gives (as the directory keeps it; None until it is read), `switches` a row for each,
and `names` the names switched on, in the order chosen. A name the list does not have is dropped, silently, once the
list is read; before that the names are kept as given. `changed()` is called when the person switches one, not when
the names are set from a draft or a run.
"""
from typing import Any, Callable, Dict, List, Optional

from gi.repository import Adw, Gtk


class ToolSwitches:
    def __init__(self, listbox: Gtk.ListBox, changed: Callable[[], Any]):
        self.list = listbox
        self.changed = changed
        self.tools: Optional[List[Dict[str, Any]]] = None
        self.switches: Dict[str, Adw.SwitchRow] = {}
        self.names: List[str] = []
        self.restoring = False

    def set_tool_list(self, tools):
        """A switch for each tool of `tools`, on as `names` says; None while the list is not read."""
        self.tools = list(tools) if tools is not None else None
        child = self.list.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.list.remove(child)
            child = following
        self.switches = {}
        for tool in self.tools or ():
            row = Adw.SwitchRow(title=tool['title'], use_markup=False, title_lines=2,
                                tooltip_text=tool.get('description') or None)
            row.set_active(tool['name'] in self.names)
            row.connect('notify::active', self._switched, tool['name'])
            self.list.append(row)
            self.switches[tool['name']] = row
        if self.tools is not None:
            self.names = [name for name in self.names if name in self.switches]

    def set_names(self, names):
        """Switch on `names` and no other; before the list is read they are kept as given."""
        wanted = [name for name in names if isinstance(name, str)]
        if self.tools is not None:
            wanted = [name for name in wanted if name in self.switches]
        self.names = list(dict.fromkeys(wanted))
        restoring, self.restoring = self.restoring, True
        try:
            for name, row in self.switches.items():
                row.set_active(name in self.names)
        finally:
            self.restoring = restoring

    def _switched(self, row, _spec, name):
        if row.get_active() and name not in self.names:
            self.names.append(name)
        elif not row.get_active() and name in self.names:
            self.names.remove(name)
        if not self.restoring:
            self.changed()

    def on(self):
        """The names switched on, in the list's order."""
        return [tool['name'] for tool in self.tools or () if tool['name'] in self.names]

    def unread(self):
        """Whether names are switched on while the list is not read: what is sent now would go without them."""
        return self.tools is None and bool(self.names)
