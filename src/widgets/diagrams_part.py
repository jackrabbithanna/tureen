"""**Diagrams**, on a project's page (step 25, WP-470): the named diagrams of the project that are not removed (`DiagramsPart`), by name, as `projectDiagrams/list` gives them. Each has its title, and
under it its name, its newest version and how many plans show it; **Open**, its window (`project_windows`); and a menu with **Remove…**. The part is away with none.

**Removing one** is the person's, since there may be no session to ask for it. The question names the plans that show it and which of them were approved with it (`remove_words`).

A title and a name are others' text: shown on one line, with nothing in them hidden and no markup."""
from gettext import gettext as _, ngettext
from typing import Any, Callable, List

from gi.repository import Adw, Gio, Gtk

from . import project_windows
from .kept_rows import KeptRows
from .project_parts import describe, part_head
from .timeline import visible_line


def shown_words(diagram: dict) -> str:
    """What stands under a diagram's title."""
    count = len(diagram['plans'])
    # Translators: under the title of a diagram on a project's page: {name} is the diagram's own name, {version} the number of its newest version.
    return (ngettext('{name} · version {version}, shown in {n} plan', '{name} · version {version}, shown in {n} plans', count) if count
            else _('{name} · version {version}, shown in no plan')).format(name=visible_line(diagram['name']), version=diagram['version'], n=count)


def remove_words(diagram: dict) -> str:
    """What Remove… asks about: the plans that show the diagram, and what becomes of those approved with it."""
    lines = [_('“{title}” is removed from this project.').format(title=visible_line(diagram['title'] or diagram['name']))]
    if not diagram['plans']:
        return '\n\n'.join([*lines, _('No plan shows it.')])
    # Translators: in a list of plans, each by its number and its name: the person approved this plan as it showed the diagram that is to be removed.
    listed = [(_('{number}. {plan} (approved with it)') if each['approved'] is not None else '{number}. {plan}').format(number=each['number'], plan=visible_line(each['name']))
              for each in diagram['plans']]
    lines.append('\n'.join([_('These plans show it, and then say in its place that it is not there:'), *listed]))
    if any(each['approved'] is not None for each in diagram['plans']):
        lines.append(_('The version you approved of a plan goes on showing it as it was.'))
    return '\n\n'.join(lines)


class DiagramRow(Adw.ActionRow):
    def __init__(self, diagram_id: str, remove: Callable[[dict], Any]) -> None:
        super().__init__(use_markup=False, title_lines=2, subtitle_lines=0)
        self.diagram: dict = {}
        self.button = Gtk.Button(label=_('Open'), valign=Gtk.Align.CENTER)
        self.button.connect('clicked', lambda _button: project_windows.open_diagram({'id': diagram_id}, self.diagram['name']))
        action = Gio.SimpleAction.new('remove', None)
        action.connect('activate', lambda *_args: remove(self.diagram))
        group = Gio.SimpleActionGroup()
        group.add_action(action)
        self.insert_action_group('diagram', group)
        menu = Gio.Menu()
        menu.append(_('Remove…'), 'diagram.remove')
        self.menu = Gtk.MenuButton(icon_name='view-more-symbolic', tooltip_text=_('More Actions'), menu_model=menu, valign=Gtk.Align.CENTER, css_classes=['flat'])
        for button in (self.button, self.menu):
            self.add_suffix(button)

    def draw(self, diagram: dict) -> None:
        self.diagram = diagram
        title, words = visible_line(diagram['title'] or diagram['name']), shown_words(diagram)
        if (title, words) != (self.get_title(), self.get_subtitle()):
            self.set_title(title)
            self.set_subtitle(words)
        for button in (self.button, self.menu):
            describe(button, title)


class DiagramsPart(Gtk.Box):
    """See the module. `remove(diagram)` asks, and `rest` is what the keyboard's focus goes to as the last row goes."""

    def __init__(self, remove: Callable[[dict], Any], rest: Gtk.Widget) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self.list = KeptRows(_('Diagrams'), lambda diagram_id: DiagramRow(diagram_id, remove), lambda: rest)
        self.append(part_head(_('Diagrams')))
        self.append(self.list)

    @property
    def rows(self) -> dict:
        return self.list.rows

    def clear(self) -> None:
        self.show([])

    def show(self, diagrams: List[dict]) -> None:
        self.list.show([(each['id'], each) for each in diagrams])
        self.set_visible(bool(diagrams))


__all__ = ['DiagramRow', 'DiagramsPart', 'remove_words', 'shown_words']
