"""A skill's files (step 13, WP-296): their names and sizes (`look`), one hash of them all, by which a skill changed
since the person switched it on is told (`digest`), and whether any is a script (`has_scripts`). Nothing is run, no
link is followed, and nothing blocks. No widgets.

**The hash** is SHA-256 over every file by its relative name and its content, by name; a link is its target's text.
Content is read for the first `FILES_MOST` files and `BYTES_MOST` bytes in all, an import's own limits. Past either,
the rest is hashed by name, size and time of change (the inode's, which no program sets back), and so is a file that
cannot be read; the skill's content is then not in the hash `whole`, and the answer says so.

**A skill is watched** (`Files.watched`) where no change of its files can leave the hash as it was: every name was
looked at, not only the first `NAMES_MOST`, each folder was listed, and no link leads out of the skill's folder, where
what it names could change unseen. A link that cannot be followed to its end, or not within the bounds of
`tools.paths.follow`, counts as leading out. Only a watched skill's scripts may run (`skills.state`).

Each function takes `end`, a time of `time.monotonic()`: past it, it raises `Late`."""
import hashlib
import os
import stat
import time
from collections import deque
from dataclasses import dataclass
from typing import NamedTuple, Optional

from ..tools.paths import follow, within
from .reading import FILE, LOWER_FILE

FILES_MOST = 256
BYTES_MOST = 8 * 1024 * 1024
# The names looked at in one skill, folders among them.
NAMES_MOST = 20000
# The names looked at only to tell whether a skill has a script (`has_scripts`): a list asks it of every skill.
SCRIPT_NAMES_MOST = 1000
# What a name in a skill is.
REGULAR, LINK, OTHER, UNREADABLE = 'file', 'link', 'other', 'unreadable'
SCRIPTS = 'scripts/'
# Files that are programs by their name, for one run as `python3 run.py`, with no first line or mode that says so.
PROGRAMS = ('.py', '.sh', '.bash', '.zsh', '.fish', '.js', '.mjs', '.cjs', '.ts', '.rb', '.pl', '.php', '.lua', '.r',
            '.ps1', '.bat', '.cmd', '.exe')
_PIECE = 1024 * 1024
_OPEN = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC


class Late(Exception):
    """The time given for a skill's files is over."""


def _in_time(end: Optional[float]):
    if end is not None and time.monotonic() > end:
        raise Late()


@dataclass(frozen=True)
class File:
    """A file of a skill: its name in the skill's folder, what it is, its size, its mode and when it last changed."""
    name: str
    kind: str
    size: int = 0
    mode: int = 0
    changed: int = 0


@dataclass(frozen=True)
class Files:
    """A skill's files by name, whether there are more than were looked at, and whether the skill is watched."""
    folder: str
    files: tuple
    more: bool
    watched: bool


class Digest(NamedTuple):
    """The hash of a skill's files, and whether the content of every one is in it."""
    hash: str
    whole: bool


def _leads_out(path: str, top: str, end: Optional[float]) -> bool:
    """Whether a link ends outside the folder `top`, a real path, or cannot be followed to its end."""
    try:
        return not within(follow(path, strict=True, end=end), top)
    except (OSError, ValueError):
        return True


def look(folder: str, most: Optional[int] = None, end: Optional[float] = None) -> Files:
    """The files of the skill in `folder`, through at most `most` names (`NAMES_MOST` when None)."""
    most = NAMES_MOST if most is None else most
    found, waiting, count, more, watched = [], deque(['']), 0, False, True
    try:
        top = follow(folder, end=end)
    except OSError:
        _in_time(end)
        return Files(folder, (File('.', UNREADABLE),), False, False)
    while waiting and not more:
        inside = waiting.popleft()
        names: list = []
        try:
            with os.scandir(os.path.join(folder, inside)) as entries:
                for entry in entries:
                    if count >= most:
                        more = True
                        break
                    count += 1
                    names.append(entry.name)
        except OSError:
            found.append(File(inside or '.', UNREADABLE))
            watched = False
        for name in sorted(names):
            _in_time(end)
            name = os.path.join(inside, name)
            try:
                info = os.lstat(os.path.join(folder, name))
            except OSError:
                found.append(File(name, UNREADABLE))
                watched = False
                continue
            if stat.S_ISDIR(info.st_mode):
                waiting.append(name)
                continue
            kind = REGULAR if stat.S_ISREG(info.st_mode) else LINK if stat.S_ISLNK(info.st_mode) else OTHER
            if kind == LINK and _leads_out(os.path.join(folder, name), top, end):
                _in_time(end)
                watched = False
            found.append(File(name, kind, info.st_size, stat.S_IMODE(info.st_mode), info.st_ctime_ns))
    return Files(folder, tuple(sorted(found, key=lambda file: os.fsencode(file.name))), more, watched and not more)


def content_hash(path: str, most: int) -> Optional[tuple]:
    """(the hash of a regular file's content, its bytes), or None for one longer than `most` or no regular file."""
    fd = os.open(path, _OPEN)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > most:
            return None
        made, count = hashlib.sha256(), 0
        while count <= most:
            piece = os.read(fd, min(_PIECE, most + 1 - count))
            if not piece:
                return made.hexdigest(), count
            made.update(piece)
            count += len(piece)
        return None
    finally:
        os.close(fd)


def digest(files: Files, end: Optional[float] = None) -> Digest:
    """The hash of a skill's files (see the module)."""
    made, whole = hashlib.sha256(), files.watched
    read = taken = 0
    past = False
    for file in files.files:
        _in_time(end)
        path = os.path.join(files.folder, file.name)
        how, said = 'about', f'{file.kind} {file.size} {file.changed}'.encode()
        try:
            if file.kind == LINK:
                how, said = 'link', os.fsencode(os.readlink(path))
            elif file.kind == REGULAR and not past:
                content = content_hash(path, BYTES_MOST - taken) if read < FILES_MOST else None
                if content is None:
                    past = True
                else:
                    how, said = 'content', content[0].encode()
                    read, taken = read + 1, taken + content[1]
        except OSError:
            pass
        if how == 'about' and file.kind != OTHER:
            whole = False
        # No name and no target holds a NUL, so no two skills are written the same way.
        made.update(b'\0'.join((how.encode(), os.fsencode(file.name), said, b'')))
    return Digest(made.hexdigest(), whole)


def _begins_as_program(path: str) -> bool:
    try:
        fd = os.open(path, _OPEN)
        try:
            return stat.S_ISREG(os.fstat(fd).st_mode) and os.read(fd, 2) == b'#!'
        finally:
            os.close(fd)
    except OSError:
        return False


def _named_script(file: File) -> bool:
    """Whether a file is a script by its name or its mode, with nothing of it read."""
    return (file.name.startswith(SCRIPTS) or file.name.lower().endswith(PROGRAMS)
            or file.name == SCRIPTS[:-1] and file.kind in (LINK, UNREADABLE)
            or file.kind == REGULAR and bool(file.mode & 0o111))


def scripts(files: Files, end: Optional[float] = None) -> list:
    """The names of a skill's scripts, of the files that were looked at: a file or a link under `scripts/`, or one that is
    a program by its name's ending, a file that is one by its mode or its first line, or a `scripts` that is itself a link
    or cannot be listed."""
    made = []
    for file in files.files:
        _in_time(end)
        if file.name not in (FILE, LOWER_FILE) and (_named_script(file) or file.kind == REGULAR and _begins_as_program(
                os.path.join(files.folder, file.name))):
            made.append(file.name)
    return made


def has_scripts(files: Files, end: Optional[float] = None) -> bool:
    """Whether a skill has a script (`scripts`). True as well for a skill of more files than are looked at, where one may
    be."""
    if files.more or len(files.files) > FILES_MOST:
        return True
    others = [file for file in files.files if file.name not in (FILE, LOWER_FILE)]
    if any(map(_named_script, others)):
        return True
    for file in others:
        _in_time(end)
        if file.kind == REGULAR and _begins_as_program(os.path.join(files.folder, file.name)):
            return True
    return False
