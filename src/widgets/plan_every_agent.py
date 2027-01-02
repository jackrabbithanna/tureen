"""The sections of a project's plan that every agent of it is sent (step 25, WP-469). **For Every Agent,** in a menu at a heading under Contents, marks the section or takes the mark back, and a marked one
says so under its words (`HeadingRow`). Below the contents (`EveryAgent`) stand about how many tokens they take together, one inside another counted once, and whether that is more than an agent is sure to
be given; and the marks that the newest version has no section for, each with Remove.

A mark is of the newest version, so the menu is offered where that is the one shown. It is the person's alone, and no part of an approval."""
from gettext import gettext as _, ngettext
from typing import Callable, List, Optional

from gi.repository import Gio, GLib, Gtk

from ..plan_sections import outer_tokens
from .kept_rows import KeptRows
from .plan_comment_list import handed_on
from .project_parts import describe
from .timeline import visible_line
from .writing_in_place import said, words_label

# The part of a note's share over which not all of these sections are sure to be given whole.
SHARE = 4


class HeadingRow(Gtk.ListBoxRow):
    """A heading under Contents, `label` its words: under them that every agent is sent its section, and beside them the menu. `change(name, marked)` marks the section of this name, or takes its
    mark back."""

    def __init__(self, label: Gtk.Label, change: Callable[[str, bool], None]) -> None:
        super().__init__()
        self.label = label
        self.sign = words_label('caption', 'dim-label', margin_start=label.get_margin_start())
        self.button = Gtk.MenuButton(icon_name='view-more-symbolic', tooltip_text=_('More Actions'), valign=Gtk.Align.CENTER, css_classes=['flat'])
        self.button.update_property([Gtk.AccessibleProperty.LABEL], [_('More Actions')])
        describe(self.button, label.get_text())
        self._change = change
        self.name: Optional[str] = None
        self.action = Gio.SimpleAction.new_stateful('every-agent', None, GLib.Variant('b', False))
        self.action.connect('activate', lambda _action, _given: self._change(self.name, not self.marked) if self.name is not None else None)
        self.button.set_create_popup_func(self._made)  # its menu is made as it is opened: a long document has many headings
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        text.append(label)
        text.append(self.sign)
        box = Gtk.Box(spacing=6)
        box.append(text)
        box.append(self.button)
        self.set_child(box)

    def word(self, words: str, indent: int) -> None:
        """Another heading in this row."""
        self.label.set_text(words)
        for widget in (self.label, self.sign):
            widget.set_margin_start(indent)
        describe(self.button, words)

    @property
    def marked(self) -> bool:
        return self.action.get_state().get_boolean()

    def _made(self, button: Gtk.MenuButton) -> None:
        if button.get_popover() is None:
            menu, actions = Gio.Menu(), Gio.SimpleActionGroup()
            # Translators: in the menu of a heading of a plan: its section is sent to every agent that works on the plan.
            menu.append(_('For Every Agent'), 'heading.every-agent')
            actions.add_action(self.action)
            button.insert_action_group('heading', actions)
            button.set_popover(Gtk.PopoverMenu.new_from_model(menu))

    def tell(self, name: Optional[str], marked: bool) -> None:
        """Which section it is of, None where the menu is not offered, and whether that is marked."""
        self.name = name
        self.action.set_state(GLib.Variant('b', marked))
        said(self.sign, _('For every agent') if marked else '')
        if name is None:
            handed_on(self.button, self)
        self.button.set_visible(name is not None)


class GoneRow(Gtk.ListBoxRow):
    """A mark with no section in the newest version."""

    def __init__(self, remove: Callable[[dict], None]) -> None:
        super().__init__(activatable=False, selectable=False)  # it takes the focus itself, where the one beside it goes: its button would take the next press
        self.kept: dict = {}
        self.words = words_label()
        self.button = Gtk.Button(label=_('Remove'), halign=Gtk.Align.START)
        self.button.connect('clicked', lambda _button: remove(self.kept))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
        box.append(self.words)
        box.append(self.button)
        self.set_child(box)

    def draw(self, mark: dict) -> None:
        self.kept = mark['section']
        name = visible_line(self.kept['words'])
        # Translators: of a section of a plan that was marked to be sent to every agent.
        said(self.words, (_('For every agent, but not in the newest version: “{section}”') if mark['state'] == 'gone' else
                          _('For every agent, but no longer to be told apart from another section: “{section}”')).format(section=name))
        describe(self.button, name)


class EveryAgent(Gtk.Box):
    """See the module. `remove(kept)` takes a mark back; `rest()` is what the keyboard's focus goes to where the last row goes."""

    def __init__(self, remove: Callable[[dict], None], rest: Callable[[], Gtk.Widget]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False, margin_start=6)
        self.tokens, self.much = words_label('caption'), words_label('caption', 'dim-label')
        self.gone = KeptRows(_('For Every Agent'), lambda _key: GoneRow(remove), rest)
        for child in (self.tokens, self.much, self.gone):
            self.append(child)

    def draw(self, plan: dict, sections: Optional[List[dict]]) -> None:
        """`sections` are all of the newest version, None while they are not read: what is marked is not added up before."""
        names = [mark['name'] for mark in plan['everyAgent'] if mark['state'] == 'found']
        count = outer_tokens(sections, names) if sections is not None else 0
        said(self.tokens, ngettext('For every agent: about {n} token', 'For every agent: about {n} tokens', count).format(n=f'{count:,}') if count else '')
        share = plan['noteShare']
        said(self.much, _('That is more than a quarter of what an agent is told of a plan at once, so some are only named to it as required reading.')
             if share is not None and count * SHARE > share else '')
        marks: List[tuple] = [(repr(sorted(mark['section'].items())), mark) for mark in plan['everyAgent'] if mark['state'] != 'found']
        self.gone.show(marks)
        self.set_visible(bool(count or marks))


__all__ = ['EveryAgent', 'HeadingRow']
