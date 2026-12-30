"""How a session's state (`session_states`, WP-435) is shown at the end of its row, in the sidebars and on a project's page: a
symbol of its own for each state, so that none is told by its colour, with the words as its tooltip and for a reader of the
screen; nothing for a session of no state. And `RowWords`, `place` and
`reveal`, for a row the sidebar makes itself."""
from typing import Optional

from gi.repository import Adw, Gtk

from ..engine import names
from ..run_words import session_state_tip

ICONS = {names.SESSION_WAITING: 'tureen-asking-symbolic', names.SESSION_PAUSED: 'media-playback-pause-symbolic',
         names.SESSION_WORKING: 'content-loading-symbolic', names.SESSION_QUEUED: 'tureen-queued-symbolic',
         names.SESSION_FAILED: 'dialog-error-symbolic', names.SESSION_FINISHED: 'object-select-symbolic'}


class RowWords:
    """Words of what `widget` shows, told as the description of the list's row that holds it: an `Adw.SidebarItem` is no
    widget, and its row is made, and made anew, by the sidebar as it comes to be seen."""

    def __init__(self, widget: Gtk.Widget) -> None:
        self.widget, self.words = widget, ''
        self.row: Optional[Gtk.Widget] = None
        widget.connect('map', lambda *_args: self._mapped())
        widget.connect('unmap', lambda *_args: self._forget())

    def say(self, words: str) -> None:
        if words != self.words:
            self.words = words
            if self.row is not None:
                self._tell()

    def _mapped(self) -> None:
        self._forget()
        self.row = self.widget.get_ancestor(Gtk.ListBoxRow)
        if self.row is not None:
            self._tell()

    def _tell(self) -> None:
        assert self.row is not None
        if self.words:
            self.row.update_property([Gtk.AccessibleProperty.DESCRIPTION], [self.words])
        else:
            self.row.reset_property(Gtk.AccessibleProperty.DESCRIPTION)

    def _forget(self) -> None:
        row, self.row = self.row, None
        if row is not None:
            row.reset_property(Gtk.AccessibleProperty.DESCRIPTION)


def _unfocus(suffix: Gtk.Widget) -> bool:
    """Take the keyboard's focus from the row the suffix is in; whether the row had it. No name for the row outlives this."""
    row, root = suffix.get_ancestor(Gtk.ListBoxRow), suffix.get_root()
    focus = root.get_focus() if isinstance(root, Gtk.Root) else None
    if row is None or focus is None or not (focus is row or focus.is_ancestor(row)):
        return False
    root.set_focus(None)
    return True


def place(item: Adw.SidebarItem, section: Adw.SidebarSection, position: int, suffix: Optional[Gtk.Widget]) -> None:
    """Put a sidebar's item at a place, taken from the one it had, with its suffix, which one row can hold at a time.

    The sidebar makes a new row. The old one, while anything still has it (the keyboard's focus does), follows its item all the
    same, and would take the suffix from the new one. So the focus is taken from it first, and given to the new row."""
    focused = False
    if item.get_section() is not None:
        focused = suffix is not None and _unfocus(suffix)
        item.set_suffix(None)
        item.get_section().remove(item)
    section.insert(item, position)
    if suffix is not None:
        item.set_suffix(suffix)
        if focused and (row := suffix.get_ancestor(Gtk.ListBoxRow)) is not None:
            row.grab_focus()


def reveal(item: Adw.SidebarItem, visible: bool, suffix: Optional[Gtk.Widget]) -> None:
    """Show or hide a sidebar's item where it is. A row that goes lets go of the keyboard's focus first, as in `place`."""
    if item.get_visible() != visible:
        if not visible and suffix is not None:
            _unfocus(suffix)
        item.set_visible(visible)


class StateMark(Gtk.Image):
    """A state's symbol; away while there is none."""

    def __init__(self, state: Optional[str] = None) -> None:
        super().__init__(visible=False)
        self.state: Optional[str] = None
        self.show_state(state)

    def show_state(self, state: Optional[str]) -> str:
        """Show a state, one of `names.SESSION_STATES` or None; its words."""
        words = session_state_tip(state)
        if state != self.state:
            self.state = state
            if state is not None:
                self.set_from_icon_name(ICONS[state])
                self.set_tooltip_text(words)
                self.update_property([Gtk.AccessibleProperty.LABEL], [words])
            self.set_visible(state is not None)
        return words


__all__ = ['ICONS', 'RowWords', 'StateMark', 'place', 'reveal']
