"""Files handed to the window to open (GApplication's `Open`: the desktop's Open With, a `file:` argument of the
launcher's): each read through Gio, which reads a document portal's file as any other, one with no path too, and
what it is decided from its content, never its name. An image attaches to a new chat (`TureenWindow.open_files`);
anything else is refused in words that name it. Headless: the window hands in its own decoding of an image.

`kind_of` is the one place where what a file is gets decided."""
from dataclasses import dataclass
from gettext import gettext as _
from typing import Callable, Iterable, List, Optional

from gi.repository import Gio, GLib

from . import sent_files

IMAGE = 'image'
# The images the desktop file offers to open (its `MimeType`), as their content's type.
IMAGE_TYPES = ('image/png', 'image/jpeg', 'image/webp', 'image/gif')
# How much of a file its type is guessed from, and how much is read at a time.
HEAD = 4096
PIECE = 1024 * 1024
# Addresses of the web, which are no files the desktop hands over and which Gio would fetch: never read.
WEB = ('http', 'https', 'ftp')


@dataclass
class Opened:
    """A file handed over: its name, and its kind (`IMAGE`) and bytes, or the words that refuse it."""
    name: str
    kind: Optional[str] = None
    data: bytes = b''
    refused: str = ''


def kind_of(content_type: str) -> Optional[str]:
    """What Tureen opens a file whose content is of `content_type` as: `IMAGE`, or None, a file it does not open."""
    return IMAGE if content_type in IMAGE_TYPES else None


def _read(stream: Gio.InputStream, most: int, data: bytes = b'') -> bytes:
    """What `stream` holds, up to `most` bytes in all with `data`, read before."""
    while len(data) < most:
        piece = stream.read_bytes(min(PIECE, most - len(data)), None).get_data() or b''
        if not piece:
            break
        data += piece
    return data


def read(file: Gio.File, decode: Optional[Callable[[bytes], object]] = None) -> Opened:
    """One file, read and decided: a folder, a file that cannot be read, one that is not a type Tureen opens by its
    first bytes, an address of the web (never fetched), or one larger than the chat takes is refused. `decode` raises
    for an image that cannot be shown."""
    name = file.get_basename() or file.get_uri()
    unreadable = Opened(name, refused=_('“{0}” could not be read.').format(name))
    unopened = Opened(name, refused=_('“{0}” is not a file Tureen opens.').format(name))
    most = sent_files.IMAGE_BYTES
    if (file.get_uri_scheme() or '').lower() in WEB:
        return unopened
    try:
        kind = file.query_info('standard::type', Gio.FileQueryInfoFlags.NONE, None).get_file_type()
        if kind == Gio.FileType.DIRECTORY:
            return Opened(name, refused=_('“{0}” is a folder.').format(name))
        if kind != Gio.FileType.REGULAR:
            return unreadable  # a pipe or a device, which a read could wait on for ever
        stream = file.read(None)
        try:
            data = _read(stream, HEAD)
            content_type, _uncertain = Gio.content_type_guess(None, data)
            found = kind_of(content_type)
            if found is None:
                return unopened
            data = _read(stream, most + 1, data)
        finally:
            stream.close(None)
    except GLib.Error:
        return unreadable
    if len(data) > most:
        return Opened(name, refused=_('“{0}” is larger than {1}.').format(name, sent_files.size_words(most)))
    if decode is not None:
        try:
            decode(data)
        except (GLib.Error, ValueError):
            return unreadable
    return Opened(name, found, data)


def read_all(files: Iterable[Gio.File], decode: Optional[Callable[[bytes], object]] = None) -> List[Opened]:
    """Each file read and decided, in order. Off the main loop."""
    return [read(file, decode) for file in files]


def refusals(opened: Iterable[Opened]) -> str:
    """What was not opened and why, a line for each file; '' when everything was."""
    return '\n'.join(entry.refused for entry in opened if entry.refused)


__all__ = ['IMAGE', 'IMAGE_TYPES', 'Opened', 'kind_of', 'read', 'read_all', 'refusals']
