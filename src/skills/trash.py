"""How a skill's folder leaves Tureen's library (step 13, WP-306): to the desktop's trash, or, where there is none for it
and the person says so, for good. The daemon alone loads this, as `skills/remove` is asked. No widgets.

**The entry** (`own_entry`) is what may go, and nothing else is ever handed on: the name directly in the library's real
folder that a path found by the walk ends in. Where that is a link, it is the link itself, and what it points to stays.

**A link** is never handed to the trash: it holds nothing to lose, and the portal may go by what it leads to. It is
unlinked (`unlink`), and what it points to stays.

**To the trash** (`to_trash`) is GLib's to do: the trash of the file system the entry is on, or the desktop's portal from
the Flatpak. It moves the entry whole or not at all. The tests put a function of their own in its place.

**For good** (`delete`) checks the entry again before anything goes, looks through it first, and removes nothing of one
that holds more than `NAMES_MOST` names, is more than `DEEPEST` folders deep, or is or has in it another file system than
the library's folder is on, as something mounted there is. A folder of the library's own file system mounted there again
(a bind mount) is not told apart from the rest. No link is followed. Once the first of it has gone, a failure is
`NotWhole`: what is left is no longer the skill."""""
import contextlib
import os
import shutil
import stat
from typing import Iterator, Optional, Tuple

from ..tools.paths import follow
from .files import NAMES_MOST

DEEPEST = 64
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


class NoTrash(Exception):
    """The entry was not moved to the trash, and is as it was; the system's words say why. `unsupported`: there is no trash
    for it, by GLib's own code."""

    def __init__(self, words: str, unsupported: bool = False):
        super().__init__(words)
        self.unsupported = unsupported


class NotOwn(Exception):
    """What was to be deleted is no entry of the library's own folder. Nothing was removed."""


class TooMuch(Exception):
    """What was to be deleted is past a bound (see the module). Nothing was removed."""


class NotWhole(Exception):
    """A deletion that had begun could not be ended; the system's words say why. Some of the entry may be there still."""


def own_entry(library: str, folder: str) -> Optional[str]:
    """The path of `folder` as an entry of the library's real folder; None where it lies anywhere else, its parent's
    links followed, or is no plain path."""
    if not os.path.isabs(folder) or os.path.normpath(folder) != folder or folder == '/':
        return None
    try:
        real = follow(library, strict=True)
        return os.path.join(real, os.path.basename(folder)) if follow(os.path.dirname(folder), strict=True) == real \
            else None
    except (OSError, ValueError):
        return None


def to_trash(entry: str) -> None:
    """Move an entry of the library (`own_entry`) to the trash; NoTrash where it cannot be."""
    from gi.repository import Gio, GLib
    try:
        Gio.File.new_for_path(entry).trash(None)
    except GLib.Error as exc:
        raise NoTrash(exc.message, exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.NOT_SUPPORTED)) from None


def _weigh(folder: str, device: int) -> None:
    """Look through a folder of the library, a link in it not followed; TooMuch where it is past a bound, or it or
    a folder in it is on another file system than `device`."""
    count, waiting = 0, [(folder, 1)]
    while waiting:
        path, deep = waiting.pop()
        if deep > DEEPEST or os.lstat(path).st_dev != device:
            raise TooMuch()
        with os.scandir(path) as entries:
            for entry in entries:
                count += 1
                if count > NAMES_MOST:
                    raise TooMuch()
                if entry.is_dir(follow_symlinks=False):
                    waiting.append((entry.path, deep + 1))


@contextlib.contextmanager
def _opened(library: str, entry: str) -> Iterator[Tuple[int, str, int]]:
    """An entry of the library, checked again: its folder open, its name there, and its kind of file; NotOwn for anything
    else."""
    if own_entry(library, entry) != entry:
        raise NotOwn()
    parent, name = os.path.split(entry)
    top = os.open(parent, _FOLDER)
    try:
        yield top, name, os.stat(name, dir_fd=top, follow_symlinks=False).st_mode
    finally:
        os.close(top)


def unlink(library: str, entry: str) -> bool:
    """Remove an entry of the library that is a link, the link alone; whether it was one, and nothing removed where not.
    NotOwn or an OSError with nothing removed."""
    with _opened(library, entry) as (top, name, mode):
        if not stat.S_ISLNK(mode):
            return False
        os.unlink(name, dir_fd=top)
        return True


def delete(library: str, entry: str) -> None:
    """Remove an entry of the library for good, a link as the link it is. NotOwn, TooMuch or an OSError with nothing
    removed; NotWhole once the deletion had begun."""
    with _opened(library, entry) as (top, name, mode):
        if not stat.S_ISDIR(mode):
            os.unlink(name, dir_fd=top)
            return
        _weigh(entry, os.fstat(top).st_dev)
        try:
            shutil.rmtree(name, dir_fd=top)
        except OSError as exc:
            raise NotWhole(exc.strerror or '') from None
