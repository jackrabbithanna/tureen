"""The Flatpak's workspace (step 7, WP-185, C34): where the Flatpak's agent works when nothing else is granted, a
folder no person would look in, so its files are listed in the New Agent tab and can be exported. Headless; files
alone, no process.

**One workspace,** `default`, in the folder `workspaces` of Tureen's data folder (`paths.workspace_of`): C34 and CF7
say "a workspace" and no more, so there is one, made on first use (`make`, as it is granted, mode 0o700) and kept.
It is the one folder of Tureen's own a run may have; the data folder itself, the database, the logs and the keyring
file stay out of reach (`paths.owned`), and the Flatpak's sandbox for commands is given the workspace alone.

**The list** (`files`): its regular files, by path from the workspace, with their sizes, the first `FILES_SHOWN` in
the order of their paths, of a walk that follows no link and goes no further than `WALK_ENTRIES` entries or
`WALK_SECONDS` (`more` says the list is not whole).

**The export** (`export`) copies the workspace's regular files, by the same walk, into a folder the person chose (in
the Flatpak, a path of the document portal, `/run/user/UID/doc/…`, which the daemon reaches as the window does): the
folders on the way are made, every part opened with no link followed on either side, so that nothing is read through
a link out of the workspace nor written through one out of the chosen folder; links and anything but a regular file
are left out and named. Refused, in words, before anything is copied: more than `EXPORT_FILES` files or
`EXPORT_BYTES` bytes, a walk past its bounds, and, unless `overwrite`, any file that is there already (each named, at
most `NAMED`); a folder of the workspace where the chosen folder has a file, or the reverse, is refused whatever
`overwrite` says. A file that grew past the bound while it was copied is cut there, and said. A file this export made
that could not be written whole is removed (never one that was there before). What is copied is said.

What a person reads is translated.
"""
import errno
import logging
import os
import stat
import time
from gettext import gettext as _

from . import paths

log = logging.getLogger(__name__)

FILES_SHOWN = 300
WALK_ENTRIES = 20_000
WALK_SECONDS = 5.0
EXPORT_FILES = 2000
EXPORT_BYTES = 512 * 1024 * 1024
NAMED = 20
READ_BYTES = 1024 * 1024
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
# Why an export was refused (`Refused.reason`).
MISSING, TOO_MANY, TOO_LARGE, EXISTS, UNFIT = 'missing', 'tooMany', 'tooLarge', 'exists', 'unfit'


class Refused(Exception):
    """An export or a list that cannot be made: the words, translated; `reason` one of `MISSING`, `TOO_MANY`,
    `TOO_LARGE`, `EXISTS`, `UNFIT`; `named`, the files it names, by path from the workspace."""

    def __init__(self, words: str, reason: str, named: tuple = ()):
        super().__init__(words)
        self.reason, self.named = reason, named


def make(data: str) -> str:
    """The workspace of the data folder `data`, made where it is not there yet (see the module); its path."""
    path = paths.workspace_of(data)
    os.makedirs(path, 0o700, exist_ok=True)
    fd = paths.open_checked(path, _FOLDER)  # a link in its place, or on the way, fails here
    os.close(fd)
    return path


class _Walk:
    """The regular files under a folder (see the module): (path from it, size), and what is left out."""

    def __init__(self, root: str, entries: int = WALK_ENTRIES, seconds: float = WALK_SECONDS):
        self.root, self.most, self.deadline = root, entries, time.monotonic() + seconds
        self.files: list = []
        self.folders: list = []
        self.left_out: list = []
        self.met = 0
        self.whole = True

    def walk(self):
        top = paths.open_checked(self.root, _FOLDER)
        waiting = [(top, '')]
        try:
            while waiting:
                fd, folder = waiting.pop()
                try:
                    with os.scandir(fd) as listing:
                        found = sorted(listing, key=lambda entry: entry.name)
                    for entry in found:
                        self.met += 1
                        if self.met > self.most or time.monotonic() > self.deadline:
                            self.whole = False
                            return
                        name = f'{folder}/{entry.name}' if folder else entry.name
                        if entry.is_dir(follow_symlinks=False):
                            try:
                                child = os.open(entry.name, _FOLDER, dir_fd=fd)
                            except OSError:
                                self.left_out.append(name)
                                continue
                            self.folders.append(name)
                            waiting.append((child, name))
                        elif entry.is_file(follow_symlinks=False):
                            self.files.append((name, entry.stat(follow_symlinks=False).st_size))
                        else:
                            self.left_out.append(name)
                finally:
                    os.close(fd)
        finally:
            for fd, _folder in waiting:
                os.close(fd)


def files(workspace: str, most: int = FILES_SHOWN) -> dict:
    """The workspace's files (see the module): `files`, each `{path, size}` sorted by path, at most `most`; `more`,
    whether there are more than those, or the walk did not finish. An empty list where it is not made yet."""
    if not os.path.isdir(workspace):
        return {'files': [], 'more': False}
    walk = _Walk(workspace)
    walk.walk()
    found = sorted(walk.files)
    return {'files': [{'path': path, 'size': size} for path, size in found[:most]],
            'more': not walk.whole or len(found) > most}


def _named(items) -> str:
    shown = list(items)[:NAMED]
    return ', '.join(shown) + (' …' if len(list(items)) > NAMED else '')


def _folder_at(top: int, parts: list, make: bool) -> int:
    """A descriptor of the folder `parts` under `top`, each part opened with no link followed, made where `make`."""
    fd = os.dup(top)
    try:
        for part in parts:
            try:
                found = os.open(part, _FOLDER, dir_fd=fd)
            except FileNotFoundError:
                if not make:
                    raise
                os.mkdir(part, 0o755, dir_fd=fd)
                found = os.open(part, _FOLDER, dir_fd=fd)
            os.close(fd)
            fd = found
    except BaseException:
        os.close(fd)
        raise
    return fd


def export(workspace: str, target: str, overwrite: bool = False, files_most: int = EXPORT_FILES,
           bytes_most: int = EXPORT_BYTES) -> dict:
    """Copy the workspace's regular files into the folder `target` (see the module): `copied`, the paths copied;
    `leftOut`, those left out (links, and anything but a file or a folder); `bytes`, how many; `cut`, a file cut at
    the bound. Refused, in words, as the module says."""
    if not isinstance(target, str) or not os.path.isabs(target) or not os.path.isdir(target):
        raise Refused(_('There is no folder at {path}.').format(path=target), MISSING)
    if paths.within(os.path.realpath(target), workspace) or paths.within(workspace, os.path.realpath(target)):
        raise Refused(_('The workspace cannot be exported into itself, nor into a folder that holds it.'), UNFIT)
    walk = _Walk(workspace)
    try:
        walk.walk()
    except OSError as error:
        raise Refused(_('The workspace could not be read ({error}).').format(error=error.strerror or error),
                      MISSING) from None
    if not walk.whole:
        raise Refused(_('The workspace holds too many entries to export at once.'), TOO_MANY)
    total = sum(size for _path, size in walk.files)
    if len(walk.files) > files_most:
        raise Refused(_('The workspace holds more files than the {most} exported at once: {count}.').format(
            count=len(walk.files), most=files_most), TOO_MANY)
    if total > bytes_most:
        raise Refused(_('The workspace’s files take {size} MB, more than the {most} MB exported at once.').format(
            size=total // (1024 * 1024) + 1, most=bytes_most // (1024 * 1024)), TOO_LARGE)
    top = os.open(target, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        there: list = []
        unfit: list = []
        for path, _size in walk.files:
            try:
                found = os.lstat(path, dir_fd=top)
            except FileNotFoundError:
                continue
            except NotADirectoryError:
                unfit.append(path)
                continue
            (there if stat.S_ISREG(found.st_mode) else unfit).append(path)
        for path in walk.folders:
            try:
                found = os.lstat(path, dir_fd=top)
            except (FileNotFoundError, NotADirectoryError):
                continue
            if not stat.S_ISDIR(found.st_mode):
                unfit.append(path)
        if unfit:
            raise Refused(_('Nothing was exported: in the folder chosen, these are not what the workspace has there '
                            '(a file where it has a folder, a link, or the reverse): {paths}.').format(
                paths=_named(unfit)), UNFIT, tuple(unfit[:NAMED]))
        if there and not overwrite:
            raise Refused(_('Nothing was exported: the folder chosen has these files already: {paths}.').format(
                paths=_named(there)), EXISTS, tuple(there[:NAMED]))
        return _copy(workspace, top, walk, overwrite, bytes_most, tuple(there))
    finally:
        os.close(top)


def _copy(workspace: str, top: int, walk: _Walk, overwrite: bool, bytes_most: int, there: tuple = ()) -> dict:
    source = paths.open_checked(workspace, _FOLDER)
    copied, cut = [], []
    written = 0
    try:
        for folder in walk.folders:
            os.close(_folder_at(top, folder.split('/'), True))
        for path, _size in walk.files:
            *parts, name = path.split('/')
            src_folder = _folder_at(source, parts, False)
            dst_folder = _folder_at(top, parts, True)
            try:
                try:
                    given = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                                    dir_fd=src_folder)
                except OSError as error:
                    if error.errno in (errno.ELOOP, errno.ENOENT):
                        continue  # made a link, or gone, since the walk
                    raise
                try:
                    info = os.fstat(given)
                    if not stat.S_ISREG(info.st_mode):
                        continue
                    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
                    made = os.open(name, flags | (os.O_TRUNC if overwrite else os.O_EXCL),
                                   (info.st_mode & 0o777) | 0o600, dir_fd=dst_folder)
                    whole = False
                    try:
                        while True:
                            data = os.read(given, READ_BYTES)
                            if not data:
                                break
                            if written + len(data) > bytes_most:
                                data = data[:max(0, bytes_most - written)]
                                cut.append(path)
                            view = memoryview(data)
                            while view:
                                view = view[os.write(made, view):]
                            written += len(data)
                            if path in cut:
                                break
                        whole = True
                    finally:
                        os.close(made)
                        if not whole and path not in there:  # made here, not written whole: not left half
                            try:
                                os.unlink(name, dir_fd=dst_folder)
                            except OSError:
                                log.warning('A part-written copy of %s could not be removed', path)
                finally:
                    os.close(given)
            finally:
                os.close(src_folder)
                os.close(dst_folder)
            copied.append(path)
            if cut:
                break
    finally:
        os.close(source)
    return {'copied': copied, 'leftOut': sorted(walk.left_out), 'bytes': written, 'cut': cut}


def exported_words(found: dict, target: str) -> str:
    """What an export did, in a person's words."""
    words = [_('Files exported to {folder}: {count}.').format(folder=target, count=len(found.get('copied') or ()))]
    if found.get('leftOut'):
        words.append(_('Left out, as they are not files: {paths}.').format(paths=_named(found['leftOut'])))
    if found.get('cut'):
        words.append(_('{path} grew while it was copied and was cut short.').format(path=found['cut'][0]))
    return ' '.join(words)


__all__ = ['EXISTS', 'Refused', 'export', 'exported_words', 'files', 'make']
