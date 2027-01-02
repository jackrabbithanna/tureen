"""What the windows of something kept in versions share: the plan document's (`plan_window`, WP-332) and a named diagram's
(`diagram_versions`, WP-401): the drop-down of versions (`Choice`), and what a version is in words (`version_words`)."""
from gettext import gettext as _
from typing import Any, List, Optional

from gi.repository import GLib, Gtk, Pango


class Choice(Gtk.DropDown):
    """A drop-down of versions, or of what else is known by a key: `offer` lists them as (number, words), the chosen one kept; `chosen(number)` is told of the
    person's own choice alone. Where that changes what is listed, the new list is put in once GTK is done with the choice: one that is taken away under it ends the process."""

    def __init__(self, label: str, chosen) -> None:
        factory = Gtk.SignalListItemFactory()
        factory.connect('setup', lambda _factory, item: item.set_child(Gtk.Label(ellipsize=Pango.EllipsizeMode.END, xalign=0)))
        factory.connect('bind', lambda _factory, item: item.get_child().set_text(item.get_item().get_string()))
        super().__init__(model=Gtk.StringList(), factory=factory)
        self.update_property([Gtk.AccessibleProperty.LABEL], [label])
        self.listed: List[tuple] = []
        self._offering = self._choosing = False
        self._waits: Optional[tuple] = None  # what was offered meanwhile
        self._chosen = chosen
        self.connect('notify::selected', self._picked)

    def _picked(self, *_args) -> None:
        at = self.get_selected()
        if not self._offering and at < len(self.listed):
            self._choosing = True
            try:
                self._chosen(self.listed[at][0])
            finally:
                self._choosing = False
            if self._waits is not None:
                GLib.idle_add(self._offer_waiting)

    def _offer_waiting(self) -> bool:
        waits, self._waits = self._waits, None
        if waits is not None:
            self.offer(*waits)
        return GLib.SOURCE_REMOVE

    def offer(self, listed: List[tuple], number: Any) -> None:
        self._waits = (listed, number) if self._choosing and listed != self.listed else None
        if self._waits is not None:
            return
        self._offering = True
        try:
            if listed != self.listed:
                self.listed = listed
                self.set_model(Gtk.StringList.new([words for _number, words in listed]))
            at = next((index for index, (each, _words) in enumerate(listed) if each == number), Gtk.INVALID_LIST_POSITION)
            if at != self.get_selected():
                self.set_selected(at)
        finally:
            self._offering = False


def newest_of(versions: List[dict]) -> Optional[int]:
    """The number of the newest of `versions`, which the engine lists newest first, that no turn replaced."""
    return next((row['version'] for row in versions if not row.get('superseded')), None)


def version_words(row: dict, newest: Optional[int], approved: Optional[int], gone: str, more: str = '') -> str:
    """What a version is, in words: `gone` for one with nothing in it, else whether it is the newest and the approved one, and
    `more`."""
    number = row['version']
    if not row.get('size'):
        is_words = [gone]
    else:
        # Translators: each of these says what a version of a plan document is, as in "Version 3 (newest, approved)".
        is_words = [_('newest')] if number == newest else []
        if number == approved:
            is_words.append(_('approved'))
        if more:
            is_words.append(more)
    if row.get('superseded'):
        is_words.append(_('from a replaced turn'))
    if not is_words:
        return _('Version {n}').format(n=number)
    # Translators: a version of a plan document, and what it is, as in "Version 3 (newest)".
    return _('Version {n} ({words})').format(n=number, words=', '.join(is_words))


__all__ = ['Choice', 'newest_of', 'version_words']
