"""Files handed to the window to open (GApplication's `Open`: the desktop's Open With, a `file:` argument of the
launcher's): each read through Gio, which reads a document portal's file as any other, one with no path too, and
what it is decided from its content, never its name. An image attaches to a new chat (`TureenWindow.open_files`); a
document, a PDF or a UTF-8 text file, is asked about there (attached as text, or imported into a collection); anything
else is refused in words that name it. Headless: the window hands in its own decoding of an image.

`kind_of` is the one place where what a file is gets decided."""
import codecs
from dataclasses import dataclass
from gettext import gettext as _
from typing import Callable, Iterable, List, Optional

from gi.repository import Gio, GLib

from . import knowledge, sent_files
from .engine import wire

IMAGE, PDF, TEXT = 'image', 'pdf', 'text'
# What the window asks about rather than attaches.
DOCUMENTS = (PDF, TEXT)
# The images the desktop file offers to open (its `MimeType`), as their content's type.
IMAGE_TYPES = ('image/png', 'image/jpeg', 'image/webp', 'image/gif')
# How much of a file its type is guessed from, and how much is read at a time.
HEAD = 4096
PIECE = 1024 * 1024
# Addresses of the web, which are no files the desktop hands over and which Gio would fetch: never read.
WEB = ('http', 'https', 'ftp')


@dataclass
class Opened:
    """A file handed over: its name, and its kind and bytes (a PDF's are not held: it is read again as it is
    imported, from `file`), or the words that refuse it."""
    name: str
    kind: Optional[str] = None
    data: bytes = b''
    refused: str = ''
    file: Optional[Gio.File] = None


def kind_of(data: bytes, whole: bool = True) -> Optional[str]:
    """What Tureen opens a file as by its content, `data`, all of it or, with `whole` false, its first bytes: `PDF`
    by its first bytes, `IMAGE` (one of `IMAGE_TYPES`), `TEXT` when it is UTF-8 with no NUL byte (plain text and
    Markdown alike, and any other text), or None, a file it does not open."""
    if data.startswith(b'%PDF-'):
        return PDF
    content_type, _uncertain = Gio.content_type_guess(None, data[:HEAD])
    if content_type in IMAGE_TYPES:
        return IMAGE
    if b'\0' in data:
        return None
    try:
        codecs.getincrementaldecoder('utf-8')().decode(data, final=whole)
    except UnicodeDecodeError:
        return None
    return TEXT


def most_of(kind: str) -> int:
    """The most a file of `kind` may hold: an image what the chat attaches, a text file what `tureen chat --file`
    takes (the wire's line, `wire.LINE_LIMIT`), a PDF what the knowledge library's import takes."""
    return {IMAGE: sent_files.IMAGE_BYTES, TEXT: wire.LINE_LIMIT, PDF: knowledge.MAX_FILE}[kind]


def _read(stream: Gio.InputStream, most: int, data: bytes = b'') -> bytes:
    """What `stream` holds, up to `most` bytes in all with `data`, read before."""
    while len(data) < most:
        piece = stream.read_bytes(min(PIECE, most - len(data)), None).get_data() or b''
        if not piece:
            break
        data += piece
    return data


def _count(stream: Gio.InputStream, most: int, size: int) -> int:
    """How many bytes `stream` holds, up to `most` and one, `size` read before; what is read is not kept."""
    while size <= most:
        piece = stream.read_bytes(min(PIECE, most + 1 - size), None).get_size()
        if not piece:
            break
        size += piece
    return size


def read(file: Gio.File, decode: Optional[Callable[[bytes], object]] = None) -> Opened:
    """One file, read and decided: a folder, a file that cannot be read, one that is not a type Tureen opens by its
    content, an address of the web (never fetched), or one larger than its kind may be (`most_of`) is refused.
    `decode` raises for an image that cannot be shown."""
    name = file.get_basename() or file.get_uri()
    unreadable = Opened(name, refused=_('“{0}” could not be read.').format(name))
    unopened = Opened(name, refused=_('“{0}” is not a file Tureen opens.').format(name))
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
            found = kind_of(data, whole=len(data) < HEAD)
            if found is None:
                return unopened
            most = most_of(found)
            if found == PDF:
                size, data = _count(stream, most, len(data)), b''
            else:
                data = _read(stream, most + 1, data)
                size = len(data)
        finally:
            stream.close(None)
    except GLib.Error:
        return unreadable
    if size > most:
        return Opened(name, refused=_('“{0}” is larger than {1}.').format(name, sent_files.size_words(most)))
    if found == TEXT and kind_of(data) != TEXT:
        return unopened
    if found == IMAGE and decode is not None:
        try:
            decode(data)
        except (GLib.Error, ValueError):
            return unreadable
    return Opened(name, found, data, file=file)


def read_all(files: Iterable[Gio.File], decode: Optional[Callable[[bytes], object]] = None) -> List[Opened]:
    """Each file read and decided, in order. Off the main loop."""
    return [read(file, decode) for file in files]


def refusals(opened: Iterable[Opened]) -> str:
    """What was not opened and why, a line for each file; '' when everything was."""
    return '\n'.join(entry.refused for entry in opened if entry.refused)


__all__ = ['DOCUMENTS', 'IMAGE', 'IMAGE_TYPES', 'Opened', 'PDF', 'TEXT', 'kind_of', 'most_of', 'read', 'read_all',
           'refusals']
