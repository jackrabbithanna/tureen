"""An unpacked skill put in Tureen's library, in one step, and what was there before let go (step 13, WP-307). The daemon
alone loads this. No widgets.

**A new skill** is its folder renamed into the library, under its name; its row is written after. A stop between the two
leaves a skill with no row, which is off.

**A replacement is never left half done** (`put`): a folder is made in the library whose name begins with a dot
(`UNFINISHED`), which the walk does not enter, and which ends in the new skill's name; the one there is renamed into it; the
new one is renamed in; and the row is written. Where one of these fails, those before it are undone. The new one's files and
folders are on the disk before the first of it (`_flush`), and the library's own folder before the row is written, so that no
power cut leaves names with nothing in them.

**Then it is finished** (`let_go`): the old one is renamed into the library as `NAME (replaced)` (`places.replaced_names`),
which the walk does not read, and the folder with the dot goes. From there it goes to the trash, or, where that refuses it,
is deleted; and where neither takes it, it stays there, in the person's sight and no skill. Restored from the trash it is that
again. Nothing here touches it any more.

**What a stop left unfinished** (`settle`, as the engine starts, with no other at work) is told by the folder with the dot
alone. Where the library has nothing under the new skill's name nor under the old one's own, the old one is put back; else it
is renamed to `NAME (replaced)` and left there. Of several the newest is first. A folder with nothing in it is removed.
Nothing is deleted and nothing goes to the trash. Whatever cannot be done is left, and logged.

`difference` tells the files of two folders apart by name, for what a replacement would change."""
import contextlib
import errno
import logging
import os
import re
import stat
import time
import uuid
from typing import Callable, NamedTuple, Optional

from ..tools.paths import follow
from . import files, trash
from .places import replaced_names

log = logging.getLogger(__name__)

UNFINISHED = '.tureen-replacing-'
_UNFINISHED = re.compile(re.escape(UNFINISHED) + '[0-9a-f]{8}-(.+)', re.DOTALL)
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
# What became of a skill that was replaced: in the trash, deleted, a link that was unlinked, or left in the library.
OLD = TRASHED, DELETED, UNLINKED, LEFT = ('trash', 'deleted', 'unlinked', 'left')


class Taken(Exception):
    """The library holds something else under the name. Nothing was changed."""


def _flush_one(path: str, how: int) -> None:
    fd = os.open(path, how)
    try:
        os.fsync(fd)
    except OSError as exc:
        if how != _FOLDER or exc.errno not in (errno.EINVAL, errno.ENOTSUP):  # a file system with nothing to do for a folder
            raise
    finally:
        os.close(fd)


def _flush(folder: str) -> None:
    """Have an unpacked skill's files and folders on the disk."""
    for inside, _folders, names in os.walk(folder):
        for name in names:
            _flush_one(os.path.join(inside, name), _FILE)
        _flush_one(inside, _FOLDER)


def put(library: str, made: str, name: str, old: Optional[str], write: Callable[[], object]) -> Optional[str]:
    """Rename the unpacked skill `made` into the library, a real path, as `name`, in the place of its entry `old` where
    one is given, and call `write`, which keeps the row; the path aside of what was there. Where any of it fails, all is as
    it was, and the error is raised; `Taken` where another entry has the name."""
    goal = os.path.join(library, name)
    if goal != old and os.path.lexists(goal):
        raise Taken()
    _flush(made)
    aside = None
    if old is not None:
        folder = os.path.join(library, f'{UNFINISHED}{uuid.uuid4().hex[:8]}-{name}')
        os.mkdir(folder, 0o700)
        aside = os.path.join(folder, os.path.basename(old))
    try:
        if old is not None and aside is not None:
            os.rename(old, aside)
            _flush_one(os.path.dirname(aside), _FOLDER)
        try:
            os.rename(made, goal)
            try:
                _flush_one(library, _FOLDER)
                write()
            except BaseException:
                os.rename(goal, made)
                raise
        except BaseException:
            if old is not None and aside is not None:
                os.rename(aside, old)
            raise
    except BaseException:
        if aside is not None:
            with contextlib.suppress(OSError):
                os.rmdir(os.path.dirname(aside))
        raise
    return aside


def _finished(library: str, aside: str, name: str) -> str:
    """Rename what `put` left aside to a name that says it was replaced, and remove the folder it was in; its path."""
    free = next(goal for each in replaced_names(name, uuid.uuid4().hex[:8])
                if not os.path.lexists(goal := os.path.join(library, each)))
    os.rename(aside, free)
    with contextlib.suppress(OSError):  # with nothing in it the next start removes it
        os.rmdir(os.path.dirname(aside))
    return free


def let_go(library: str, aside: str, name: str) -> tuple:
    """Take away what `put` left aside of the skill `name`: (what became of it, `OLD`; where it is, for one that is
    `LEFT`)."""
    at = aside
    try:
        at = _finished(library, aside, name)
        if trash.unlink(library, at):
            return UNLINKED, None
        try:
            trash.to_trash(at)
            return TRASHED, None
        except trash.NoTrash:
            trash.delete(library, at)
            return DELETED, None
    except (OSError, trash.NotOwn, trash.TooMuch, trash.NotWhole):
        log.warning('A skill that was replaced could not be taken away', exc_info=True)
        return LEFT, at


def settle(library: str) -> None:
    """Put back, or name as replaced, what a stop left unfinished in the library (see the module)."""
    try:
        library = follow(library, strict=True)
        held = [(os.lstat(os.path.join(library, name)), name) for name in os.listdir(library) if _UNFINISHED.fullmatch(name)]
    except OSError:
        return
    for info, holder in sorted(held, key=lambda each: (-each[0].st_mtime_ns, each[1])):
        folder, found = os.path.join(library, holder), _UNFINISHED.fullmatch(holder)
        try:
            if found is None or not stat.S_ISDIR(info.st_mode):
                continue
            entries = os.listdir(folder)
            if not entries:
                os.rmdir(folder)
            elif len(entries) == 1:  # as `put` makes it; any other is not its own
                aside, before = os.path.join(folder, entries[0]), os.path.join(library, entries[0])
                if os.path.lexists(os.path.join(library, found[1])) or os.path.lexists(before):
                    _finished(library, aside, found[1])
                else:
                    os.rename(aside, before)
                    os.rmdir(folder)
        except OSError:
            log.warning('A skill left unfinished in the library could not be settled', exc_info=True)


class Difference(NamedTuple):
    """The names of the files a replacement would add, remove and change."""
    added: list
    removed: list
    changed: list


def difference(old: files.Files, new: files.Files, end: Optional[float] = None) -> Difference:
    """What of the files of `old` is other in `new`, both looked at, `new` within an import's limits: a file is changed
    where its kind, its content or whether it may be executed is. `files.Late` past `end`, a time of `time.monotonic()`."""
    before, after = {file.name: file for file in old.files}, {file.name: file for file in new.files}

    def same(name: str) -> bool:
        if end is not None and time.monotonic() > end:
            raise files.Late()
        one, other = before[name], after[name]
        if one.kind != other.kind or one.size != other.size or bool(one.mode & 0o111) != bool(other.mode & 0o111):
            return False
        try:
            content = files.content_hash(os.path.join(new.folder, name), other.size)
            return content is not None and content == files.content_hash(os.path.join(old.folder, name), other.size)
        except OSError:
            return False
    return Difference([name for name in after if name not in before], [name for name in before if name not in after],
                      [name for name in after if name in before and not same(name)])
