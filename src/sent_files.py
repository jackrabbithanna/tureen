"""A file sent to Tureen with a request, as the command and the window both send one: how large it may be, how large
it may be to ride in the message itself, its media type, its size in words, and a text file as a prompt holds it.
Headless."""
import io
import mimetypes
import time
from gettext import gettext as _
from typing import Optional

# The most a file sent to the daemon may hold: the daemon's limit on an upload (`engine.own.MOST_UPLOAD_BYTES`).
MOST_BYTES = 64 * 1024 * 1024
# The largest image the window attaches to a chat, by hand or opened from the desktop (`open_files`).
IMAGE_BYTES = 50 * 1024 * 1024
# Up to this, a file rides in the request as a `raw` part; above it, it is uploaded first (the protocol's "large").
RAW_BYTES = 256 * 1024
# A PDF's media type: a chat sends one as a document, to a host and model that read them.
PDF = 'application/pdf'
# The name every PDF is sent to a model's host under, where the host takes one: the name of the person's
# file is kept with their message (`chat_run.request_message`), and sent to no host.
FILE_NAME = 'document.pdf'
# The most a PDF page's content holds, decompressed, for its text to be taken out; and how long a command looks for a
# page with a text (`is_scan`) before it leaves that to the run.
PAGE_CONTENT = 20 * 1024 * 1024
SCAN_SECONDS = 60.0
# A file's media type by its first bytes.
MAGIC = ((b'\x89PNG\r\n\x1a\n', 'image/png'), (b'\xff\xd8\xff', 'image/jpeg'), (b'GIF87a', 'image/gif'),
         (b'GIF89a', 'image/gif'), (b'%PDF-', 'application/pdf'))


def size_words(size: int) -> str:
    """A size in MiB, in words."""
    return _('{0} MiB').format(f'{size / (1024 * 1024):g}')


def media_of(path: str, data: bytes) -> str:
    """A file's media type: by its first bytes, else by its name's extension, else `application/octet-stream`."""
    for magic, media in MAGIC:
        if data.startswith(magic):
            return media
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    guessed, _encoding = mimetypes.guess_type(path, strict=False)
    return guessed or 'application/octet-stream'


def is_pdf(data: bytes) -> bool:
    """Whether bytes are a PDF's by their first bytes."""
    return data.startswith(b'%PDF-')


def is_pdf_type(media_type) -> bool:
    """Whether a media type names a PDF, its case and any parameters aside (`application/PDF`,
    `application/pdf; x=y`)."""
    return isinstance(media_type, str) and media_type.split(';', 1)[0].strip().lower() == PDF


def pdf_pages(source, name: str = '') -> int:
    """How many pages a PDF has: `source` its bytes or a binary file open for reading, `name` what the words call
    it. ValueError in words for one that is not a PDF by its first bytes, has a password, cannot be read or has no
    pages. Counted once, when the PDF is attached or stored; nothing parses it again to measure it."""
    from pypdf import PdfReader
    stream = io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source
    unreadable = _('“{0}” cannot be read as a PDF.').format(name) if name else _('This PDF cannot be read.')
    head = stream.read(5)
    stream.seek(0)
    if not is_pdf(head):
        raise ValueError(unreadable)
    try:
        reader = PdfReader(stream)
        locked = reader.is_encrypted
        count = 0 if locked else len(reader.pages)
    except Exception:  # pypdf's errors on a broken file are of many kinds
        raise ValueError(unreadable) from None
    if locked:
        raise ValueError(_('“{0}” has a password. Attach a copy without one.').format(name) if name else
                         _('This PDF has a password. Attach a copy without one.'))
    if count < 1:
        raise ValueError(unreadable)
    return count


def page_text(page) -> Optional[str]:
    """The text of one page of a pypdf reader, '' for none; None for one whose content is past `PAGE_CONTENT`, which
    bounds what is handed to the text extractor."""
    contents = page.get_contents()
    if contents is not None and len(contents.get_data()) > PAGE_CONTENT:
        return None
    return page.extract_text() or ''


def is_scan(data: bytes) -> bool:
    """Whether a PDF, already found readable (`pdf_pages`), has no text on any page: false as soon as one has some, or
    cannot be read, or the looking takes longer than `SCAN_SECONDS`."""
    from pypdf import PdfReader
    deadline = time.monotonic() + SCAN_SECONDS
    try:
        for page in PdfReader(io.BytesIO(data)).pages:
            text = page_text(page)
            if text is None or text.strip() or time.monotonic() > deadline:
                return False
    except Exception:  # pypdf's errors on a broken file are of many kinds
        return False
    return True


def no_text(model: str) -> str:
    """What a scan is refused with, for a model that is sent a PDF's text alone."""
    return _('This PDF has no text that can be read: it may be a scan. The model {0} reads PDFs as text '
             'only.').format(model)


def no_documents() -> str:
    """What a PDF attached where none is taken is refused with."""
    return _('This model does not read documents.')


def remove_documents() -> str:
    """What a turn holding a PDF is refused with, where its model reads none and is sent no text in its place (an
    agent's run)."""
    return _('Remove the PDFs or select a model that reads documents to send.')


def named_text(name: str, text: str) -> str:
    """A text file as a prompt holds it, as `tureen chat --file` and the window's Open with put one there: a line
    naming it, then its text."""
    return f'{name}:\n{text}'


__all__ = ['FILE_NAME', 'IMAGE_BYTES', 'MAGIC', 'MOST_BYTES', 'PAGE_CONTENT', 'PDF', 'RAW_BYTES', 'SCAN_SECONDS',
           'is_pdf', 'is_pdf_type', 'is_scan', 'media_of', 'named_text', 'no_documents', 'no_text', 'page_text',
           'pdf_pages', 'remove_documents', 'size_words']
