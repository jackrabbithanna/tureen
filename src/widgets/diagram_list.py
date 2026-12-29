"""The Plan panel's **Diagrams** (step 20, WP-401): a row for each of the session's named diagrams that is not removed, the one
written last first: its title, and under it its name, its newest version's number and the sub-agent that drew that, if one
did; with **Open**, which opens it in its window (`diagram_window`) at that version. Not shown where the session has none.
What it lists is given (`show`), as `sessions/diagrams` has it."""
from gettext import gettext as _
from typing import Callable, List, Optional

from gi.repository import Adw, Gtk

from .timeline import visible


def drawn_words(row: dict) -> str:
    """What stands under a diagram's title."""
    newest: dict = next((each for each in row.get('versions') or () if each.get('version') == row.get('version')), {})
    by = (newest.get('by') or {}).get('name')
    if by:
        # Translators: under the title of a diagram on the agent tab's Plan page; {0} is its name, {1} its version's number
        # and {2} the name of the sub-agent that drew it.
        return _('{0} · version {1}, by {2}').format(row.get('name'), row.get('version'), by)
    # Translators: under the title of a diagram on the agent tab's Plan page; {0} is its name, {1} its version's number.
    return _('{0} · version {1}').format(row.get('name'), row.get('version'))


class DiagramList(Gtk.Box):
    """See the module. `opened(name, version)` is told of an Open pressed."""

    def __init__(self, opened: Callable[[str, int], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self.opened = opened
        self.listed: Optional[list] = None
        self.append(Gtk.Label(label=_('Diagrams'), xalign=0, css_classes=['heading'], accessible_role=Gtk.AccessibleRole.HEADING))
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'])
        self.append(self.list)
        self.rows: List[Adw.ActionRow] = []
        self.buttons: List[Gtk.Button] = []

    def show(self, diagrams: Optional[list]) -> None:
        listed = [row for row in diagrams or () if isinstance(row, dict)]
        if listed == self.listed:
            return
        self.listed = listed
        for row in self.rows:
            self.list.remove(row)
        self.rows, self.buttons = [], []
        for diagram in listed:
            row = Adw.ActionRow(use_markup=False, title=visible(diagram.get('title') or ''), subtitle=visible(drawn_words(diagram)),
                                title_lines=2, subtitle_lines=2)
            button = Gtk.Button(label=_('Open'), valign=Gtk.Align.CENTER)
            button.update_relation([Gtk.AccessibleRelation.DESCRIBED_BY],
                                   [Gtk.AccessibleList.new_from_list([row])])
            button.connect('clicked', lambda _button, one=diagram: self.opened(one['name'], one['version']))
            row.add_suffix(button)
            self.list.append(row)
            self.rows.append(row)
            self.buttons.append(button)
        self.set_visible(bool(listed))


__all__ = ['DiagramList', 'drawn_words']
