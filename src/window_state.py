"""The window's state in GSettings: its size, whether it is maximized, whether its sidebar is shown, and whether its side
pane is open and how wide; which projects' groups are folded in its sidebars (`Folds`); and the width the window has for
that pane (`PaneRoom`).

Only the window reads these and losing them costs nothing, so they are kept apart from the database.
Without the schema installed, as in a run from the build tree, the window opens at its defaults and saves nothing.
"""
import logging
from gi.repository import Gio

SCHEMA = 'io.github.jackrabbithanna.Tureen'
# The keys bound straight to the window's properties of the same meaning.
WINDOW_KEYS = (('window-height', 'default-height'), ('window-maximized', 'maximized'))
# The width is not one of them: the one saved is the window's without its side pane (`PaneRoom.without`).
WIDTH_KEY = 'window-width'
# The keys bound to what the side panes share (`side_pane.PaneState`).
PANE_KEYS = (('side-pane-shown', 'open'), ('side-pane-width', 'width'))
# The projects' groups folded in the sidebars, each `section:projectId`, and the most of them kept.
FOLDS_KEY = 'folded-projects'
MOST_FOLDS = 1000
# The side pane's width at first and its least, and the least it leaves the run beside it before it lies over it, in
# pixels. At `NARROW` sp or less the sidebar folds away (`narrow` in window.ui) and the window is not widened.
PANE_WIDTH = 680
PANE_LEAST = 360
RUN_LEAST = 480
NARROW = 800

log = logging.getLogger(__name__)


def window_settings(source=None):
    """The window's settings, or None when the schema is not installed.

    Looked up first: Gio.Settings.new ends the process for a schema it cannot find."""
    source = source or Gio.SettingsSchemaSource.get_default()
    schema = source.lookup(SCHEMA, True) if source is not None else None
    if schema is None:
        log.warning('The settings schema %s is not installed; the window opens at its defaults and saves nothing',
                    SCHEMA)
        return None
    return Gio.Settings.new_full(schema, None, None)


class Folds:
    """Which projects' groups the person folded, for each section of the window: the one folded last is the last kept. One that is
    not here is open. Two windows on one settings store do not follow each other's folds: each has them as its sidebar is next read."""

    def __init__(self, settings=None) -> None:
        self.settings = settings  # None where the schema is not installed: kept while the window is there
        self._kept: list = []

    def _read(self) -> list:
        return self._kept if self.settings is None else self.settings.get_strv(FOLDS_KEY)

    def folded(self, section: str) -> set:
        """The projects whose group is folded there, by their ids."""
        return {project for name, _colon, project in (each.partition(':') for each in self._read()) if name == section}

    def fold(self, section: str, project_id: str, folded: bool, projects) -> None:
        """Fold or open a group. What is kept of a project that is not among `projects`, the ids of all there are, goes."""
        ours, there = f'{section}:{project_id}', set(projects)
        kept = [each for each in self._read() if each != ours and each.partition(':')[2] in there]
        kept = [*kept, *([ours] if folded else [])][-MOST_FOLDS:]
        if self.settings is None:
            self._kept = kept
        else:
            self.settings.set_strv(FOLDS_KEY, kept)


class PaneRoom:
    """What the window took of the screen for its side pane, and what of it is left to give back.

    `base` is the window's width as it took it (closed, the one asked for), `taken` how much it took. Closing the pane
    gives that back and no more: a window widened by hand since keeps what it was widened by, and one narrowed by hand is
    given back only down to `base`, the rest having gone with the narrowing. The figures are the window's normal width,
    which a maximized one keeps."""

    def __init__(self) -> None:
        self.open = False
        self.taken = self.base = 0
        self.owes = False  # closed while the window could not be narrowed: given back once it can be

    def without(self, width: int) -> int:
        """The width a window of `width` has without its pane: what is saved, and what closing asks for."""
        return width - min(self.taken, max(0, width - self.base))

    def settled(self, width: int) -> None:
        """What was asked of the window has been answered, with `width`: a window may be given less than it asked for,
        and stays as wide as its content needs."""
        self.taken = width - self.without(width)

    def grows(self, width: int, pane: int, most: int) -> int:
        """How much a window of `width` would widen by as the pane comes into view: `pane`, but for what it has for it
        already, and to no more than `most`."""
        return max(0, min(pane - (width - self.without(width)), most - width))

    def opened(self, width: int, pane: int, most: int) -> int:
        """The pane comes into view: the width to ask for, `pane` more but no more than `most`."""
        self.settled(width)
        if not self.taken:
            self.base = width
        self.open, self.owes = True, False
        grown = self.grows(width, pane, most)
        self.taken += grown
        return width + grown

    def closed(self, width: int, free: bool) -> int:
        """The pane closed: the width to ask for, `width` itself while the window is not `free` to change it."""
        self.settled(width)
        self.open, self.owes = False, not free and self.taken > 0
        if free:
            self.base = self.without(width)  # what the window keeps over it is still the pane's (`settled`)
        return self.base if free else width

    def resized(self) -> None:
        """The window resized by hand: with the pane closed and nothing owed, its whole width is the person's."""
        if not self.open and not self.owes:
            self.taken = 0
