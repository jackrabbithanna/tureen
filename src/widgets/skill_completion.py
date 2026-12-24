"""`/NAME` completed as it is typed at the head of an agent's message (step 13, WP-304). The agent tab alone makes one, for
its own message field: every other field that is a `Composer` is as it was.

While the message begins with `/` and the cursor is in its first word, a list at the cursor offers the skills whose names
hold what follows the slash (`names(typed)`, each a name and a description). Its keys are asked for first by the field's
own handler (`Composer.keys_first`): Up and Down move the mark, Enter and Tab take the one marked, Escape closes the list
until the word changes, with the message as typed. Any other key, any key with a modifier, and every key while the list is
closed or an input method composes, is the field's own.

Taken, the first word is `/NAME ` and the cursor is after it. The name stays in the message: the engine takes it off as the
run starts (`agent.by_name`)."""
from gettext import gettext as _
from typing import Any, Callable, List, Optional

from gi.repository import Gdk, Graphene, Gtk, Pango

from ..hidden_text import visible_line
from ..skill_choice import NAME_MOST, usable_name

MODIFIERS = (Gdk.ModifierType.SHIFT_MASK | Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK
             | Gdk.ModifierType.SUPER_MASK)
# How wide the list is, in pixels at the least and in characters of a description at the most.
WIDTH, CHARACTERS = 420, 60


class SkillCompletion:
    """See the module. `need()` is called as a name begins to be typed, so that the names are read; `refresh()` is for
    whoever reads them, once they are."""

    def __init__(self, composer: Any, names: Callable[[str], List[tuple]], need: Callable[[], Any]) -> None:
        self.composer, self.view = composer, composer.view
        self.names, self.need = names, need
        self.offers: List[str] = []
        self._dismissed: Optional[str] = None  # the word the list was closed on
        self._taking = False
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.BROWSE, activate_on_single_click=True, focusable=False,
                                css_classes=['navigation-sidebar'])
        self.list.update_property([Gtk.AccessibleProperty.LABEL], [_('Skills')])
        self.list.connect('row-activated', lambda _list, row: self.take(row.get_index()))
        self.popover = Gtk.Popover(autohide=False, has_arrow=False, position=Gtk.PositionType.BOTTOM,
                                   halign=Gtk.Align.START, child=self.list)
        self.popover.set_size_request(WIDTH, -1)
        composer.keys_first = self.key
        buffer = self.view.get_buffer()
        buffer.connect('changed', lambda *_args: self.refresh())
        buffer.connect('notify::cursor-position', lambda *_args: self.refresh())
        focus = Gtk.EventControllerFocus()
        focus.connect('leave', lambda *_args: self.close())
        self.view.add_controller(focus)
        composer.connect('unrealize', self._unrealized)

    @property
    def open(self) -> bool:
        return self.popover.get_visible()

    def _word_end(self) -> Gtk.TextIter:
        """Where the message's first word ends, or past where a skill's name could."""
        end = self.view.get_buffer().get_start_iter()
        while not end.is_end() and not end.get_char().isspace() and end.get_offset() < NAME_MOST + 2:
            end.forward_char()
        return end

    def typed(self) -> Optional[str]:
        """What follows the slash of the message's first word, while the cursor is in it and a skill may have such a
        name; else None."""
        buffer = self.view.get_buffer()
        start = buffer.get_start_iter()
        if start.get_char() != '/' or buffer.get_has_selection():
            return None
        end = self._word_end()
        if not 0 < buffer.get_property('cursor-position') <= end.get_offset():
            return None
        start.forward_char()
        typed = buffer.get_text(start, end, True)
        return typed if not typed or usable_name(typed) else None

    def refresh(self) -> None:
        """Offer the names again for the message as it now is, or close the list."""
        if self._taking:
            return
        typed = self.typed() if self.view.is_focus() else None
        if typed is None:
            self._dismissed = None
            self.close()
            return
        self.need()
        if typed == self._dismissed:
            return
        self._dismissed = None
        found = self.names(typed)
        if not found:
            self.close()
            return
        marked = self.list.get_selected_row()
        before = self.offers[marked.get_index()] if self.open and marked is not None else None
        self.offers = [name for name, _description in found]
        self.list.remove_all()
        for name, description in found:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            for text, classes in ((name, []), (description, ['dim-label', 'caption'])):
                box.append(Gtk.Label(label=visible_line(text), xalign=0, ellipsize=Pango.EllipsizeMode.END,
                                     max_width_chars=CHARACTERS, css_classes=classes))
            self.list.append(Gtk.ListBoxRow(child=box, focusable=False))
        self._mark(self.offers.index(before) if before in self.offers else 0)
        self._place()

    def _place(self) -> None:
        """The list shown at the cursor."""
        if self.popover.get_parent() is None:
            self.popover.set_parent(self.composer)
        buffer = self.view.get_buffer()
        found = self.view.get_iter_location(buffer.get_iter_at_mark(buffer.get_insert()))
        x, y = self.view.buffer_to_window_coords(Gtk.TextWindowType.WIDGET, found.x, found.y)
        inside, point = self.view.compute_point(self.composer, Graphene.Point().init(x, y))
        if inside:
            place = Gdk.Rectangle()
            place.x, place.y, place.width, place.height = int(point.x), int(point.y), 1, max(found.height, 1)
            self.popover.set_pointing_to(place)
        self.popover.popup()

    def _mark(self, index: int) -> None:
        self.list.select_row(self.list.get_row_at_index(index))

    def close(self) -> None:
        self.offers = []
        self.popover.popdown()

    def key(self, keyval: int, state: Gdk.ModifierType) -> bool:
        """Whether a key pressed in the field was the list's (see the module)."""
        if not self.open or not self.offers or state & MODIFIERS:
            return False
        marked = self.list.get_selected_row()
        index = marked.get_index() if marked is not None else 0
        if keyval in (Gdk.KEY_Down, Gdk.KEY_KP_Down):
            self._mark(min(index + 1, len(self.offers) - 1))
        elif keyval in (Gdk.KEY_Up, Gdk.KEY_KP_Up):
            self._mark(max(index - 1, 0))
        elif keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_Tab):
            self.take(index)
        elif keyval == Gdk.KEY_Escape:
            self._dismissed = self.typed()
            self.close()
        else:
            return False
        return True

    def take(self, index: int) -> None:
        """The skill at `index` put in the message: its first word `/NAME `, the cursor after it."""
        name, buffer = self.offers[index], self.view.get_buffer()
        self._taking = True
        try:
            buffer.begin_user_action()
            start, end = buffer.get_start_iter(), self._word_end()
            if end.get_char() == ' ':
                end.forward_char()
            buffer.delete(start, end)
            buffer.insert(buffer.get_start_iter(), f'/{name} ')
            buffer.place_cursor(buffer.get_iter_at_offset(len(name) + 2))
            buffer.end_user_action()
        finally:
            self._taking = False
        self.close()
        self.view.grab_focus()

    def _unrealized(self, *_args) -> None:
        self.close()
        if self.popover.get_parent() is not None:
            self.popover.unparent()
