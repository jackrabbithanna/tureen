"""A file sent to Tureen with a request, as the command and the window both send one: how large it may be, how large
it may be to ride in the message itself, its media type, its size in words, and a text file as a prompt holds it.
Headless."""
import mimetypes
from gettext import gettext as _

# The most a file sent to the daemon may hold: the daemon's limit on an upload (`engine.own.MOST_UPLOAD_BYTES`).
MOST_BYTES = 64 * 1024 * 1024
# The largest image the window attaches to a chat, by hand or opened from the desktop (`open_files`).
IMAGE_BYTES = 50 * 1024 * 1024
# Up to this, a file rides in the request as a `raw` part; above it, it is uploaded first (the protocol's "large").
RAW_BYTES = 256 * 1024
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


def named_text(name: str, text: str) -> str:
    """A text file as a prompt holds it, as `tureen chat --file` and the window's Open with put one there: a line
    naming it, then its text."""
    return f'{name}:\n{text}'


__all__ = ['IMAGE_BYTES', 'MAGIC', 'MOST_BYTES', 'RAW_BYTES', 'media_of', 'named_text', 'size_words']
