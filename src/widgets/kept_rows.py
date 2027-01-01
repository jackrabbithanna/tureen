"""A boxed list whose rows are kept (step 25, WP-469): each by its key as long as that is there, and drawn again in place, so that the keyboard's focus, what is opened and a text being written in a row stay while
the list is read anew. They are put in order without one of them being taken out (GTK sorts them where they are)."""
from typing import Any, Callable, Dict, List

from gi.repository import Gtk

from .plan_comment_list import handed_on
from .project_parts import holds_focus


class KeptRows(Gtk.ListBox):
    """`make(key)` makes a row, and `row.draw(data)` draws one. `rest()` is what the focus goes to where no row that stays takes it. A row that is not to have it says so (`TAKES_FOCUS` False): one that
    cannot take it itself would give it to the first button in it."""

    def __init__(self, name: str, make: Callable[[Any], Any], rest: Callable[[], Gtk.Widget]) -> None:
        super().__init__(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'])
        self.update_property([Gtk.AccessibleProperty.LABEL], [name])
        self._make, self._rest = make, rest
        self.rows: Dict[Any, Any] = {}  # by key, in order
        self._places: Dict[Any, int] = {}  # each row's place
        self.set_sort_func(lambda one, other: self._places.get(one, 0) - self._places.get(other, 0))

    def show(self, wanted: List[tuple]) -> None:
        """Have these rows, each (its key, what it is drawn of), in order."""
        keys = [key for key, _data in wanted]
        stays = set(keys)
        for key in [key for key in self.rows if key not in stays]:
            self._take_out(key, stays)
        made = [key for key in keys if key not in self.rows]
        self.rows = {key: self.rows[key] if key in self.rows else self._make(key) for key in keys}
        for key, data in wanted:
            self.rows[key].draw(data)
        places = {self.rows[key]: place for place, key in enumerate(keys)}
        moved = places != self._places
        self._places = places
        for key in made:
            self.append(self.rows[key])
        if moved:
            self.invalidate_sort()
        self.set_visible(bool(self.rows))

    def _take_out(self, key: Any, stays: set) -> None:
        """A row away, the focus with the first that takes it of those that stay: the ones after it, and then those before, the nearest first."""
        keys = list(self.rows)
        at = keys.index(key)
        row = self.rows.pop(key)
        if holds_focus(row):
            beside = [self.rows[each] for each in [*keys[at + 1:], *reversed(keys[:at])] if each in stays]
            if not any(each.get_mapped() and each.grab_focus() for each in beside if getattr(each, 'TAKES_FOCUS', True)):
                handed_on(row, self._rest())
        self._places.pop(row, None)
        self.remove(row)


__all__ = ['KeptRows']
